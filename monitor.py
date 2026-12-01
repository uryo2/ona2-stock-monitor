#!/usr/bin/env python3
"""BOOTH 商品在庫監視 & Discord 通知スクリプト (moNa2 等)."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

JST = timezone(timedelta(hours=9))
DEFAULT_ITEM_ID = "6376654"
DEFAULT_STATE_FILE = "state.json"
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)


def now_jst_str() -> str:
    return datetime.now(JST).strftime("%Y-%m-%d %H:%M:%S JST")


def fetch_item_json(item_id: str, timeout: int = 15) -> dict[str, Any]:
    """BOOTH の非公式 JSON エンドポイントから商品情報を取得する."""
    url = f"https://booth.pm/ja/items/{item_id}.json"
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
            "Accept-Language": "ja,en;q=0.9",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def parse_target_filters(raw: str | None) -> list[str]:
    if not raw:
        return []
    return [part.strip() for part in raw.split(",") if part.strip()]


def matches_filters(variation: dict[str, Any], filters: list[str]) -> bool:
    """TARGET_VARIATIONS が空なら全て対象。指定時は ID 完全一致または名前部分一致."""
    if not filters:
        return True
    var_id = str(variation.get("id", ""))
    var_name = str(variation.get("name") or "")
    for f in filters:
        if f == var_id or f.lower() in var_name.lower():
            return True
    return False


def is_variation_in_stock(item: dict[str, Any], variation: dict[str, Any]) -> bool:
    """バリエーションが購入可能（在庫あり）かを判定する."""
    if item.get("is_end_of_sale"):
        return False
    # is_empty_stock が False かつ入荷待ちでなければ在庫ありとみなす
    if variation.get("is_empty_stock", True):
        return False
    if variation.get("is_waiting_on_arrival", False):
        return False
    return True


def extract_stock_snapshot(
    item: dict[str, Any], filters: list[str]
) -> dict[str, dict[str, Any]]:
    """監視対象バリエーションの在庫スナップショットを返す."""
    snapshot: dict[str, dict[str, Any]] = {}
    variations = item.get("variations") or []

    for var in variations:
        if not matches_filters(var, filters):
            continue
        var_id = str(var.get("id"))
        snapshot[var_id] = {
            "id": var_id,
            "name": var.get("name") or item.get("name") or "(名称なし)",
            "price": var.get("price"),
            "in_stock": is_variation_in_stock(item, var),
            "status": var.get("status"),
            "small_stock": var.get("small_stock"),
        }
    return snapshot


def load_state(state_path: Path) -> dict[str, Any]:
    if not state_path.exists():
        return {}
    try:
        return json.loads(state_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        print(f"[{now_jst_str()}] state読み込み失敗（初期化します）: {exc}", file=sys.stderr)
        return {}


def save_state(state_path: Path, state: dict[str, Any]) -> None:
    state_path.write_text(
        json.dumps(state, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def format_price(price: Any) -> str:
    if isinstance(price, int):
        return f"¥{price:,}"
    if price is None:
        return "価格不明"
    return str(price)


def build_discord_payload(
    item: dict[str, Any],
    restocked: list[dict[str, Any]],
    mention: str = "",
    is_test: bool = False,
    all_snapshot: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Discord Webhook 用のペイロードを組み立てる."""
    item_name = item.get("name") or "BOOTH商品"
    item_url = item.get("url") or f"https://booth.pm/ja/items/{item.get('id', DEFAULT_ITEM_ID)}"
    images = item.get("images") or []
    thumbnail_url = images[0].get("original") if images else None

    if is_test:
        lines = []
        for info in (all_snapshot or {}).values():
            icon = "🟢 在庫あり" if info["in_stock"] else "🔴 売り切れ"
            lines.append(f"• **{info['name']}** ({format_price(info['price'])}) — {icon}")
        description = "\n".join(lines) if lines else "監視対象バリエーションが見つかりませんでした。"
        embed: dict[str, Any] = {
            "title": f"🔔 [テスト通知] {item_name} 在庫監視ステータス",
            "url": item_url,
            "description": description,
            "color": 0x3498DB,
            "footer": {"text": f"確認時刻: {now_jst_str()}"},
        }
        content = f"{mention} 在庫監視システムのテスト通知です。".strip()
    else:
        lines = []
        for info in restocked:
            small_note = " ⚠️残りわずか" if info.get("small_stock") else ""
            lines.append(
                f"• **{info['name']}** ({format_price(info['price'])}){small_note}"
            )
        embed = {
            "title": f"🎉 在庫復活！ {item_name}",
            "url": item_url,
            "description": (
                "以下のバリエーションが購入可能になりました！\n\n"
                + "\n".join(lines)
                + f"\n\n👉 [商品ページを開く]({item_url})"
            ),
            "color": 0x2ECC71,
            "footer": {"text": f"検知時刻: {now_jst_str()}"},
        }
        content = f"{mention} **{item_name}** の在庫が復活しました！".strip()

    if thumbnail_url:
        embed["thumbnail"] = {"url": thumbnail_url}

    return {
        "username": "BOOTH 在庫監視 Bot",
        "content": content,
        "embeds": [embed],
    }


def send_discord_webhook(webhook_url: str, payload: dict[str, Any], timeout: int = 15) -> None:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        webhook_url,
        data=data,
        headers={
            "Content-Type": "application/json",
            "User-Agent": USER_AGENT,
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        if resp.status not in (200, 204):
            raise RuntimeError(f"Discord Webhook returned unexpected status: {resp.status}")


def check_once(
    item_id: str,
    filters: list[str],
    state_path: Path,
    webhook_url: str,
    mention: str = "",
    is_test: bool = False,
) -> list[dict[str, Any]]:
    """1回分の在庫チェックを実行し、在庫復活したバリエーション一覧を返す."""
    item = fetch_item_json(item_id)
    snapshot = extract_stock_snapshot(item, filters)
    prev_state = load_state(state_path)
    prev_variations: dict[str, Any] = prev_state.get("variations", {})

    in_stock_count = sum(1 for v in snapshot.values() if v["in_stock"])
    print(
        f"[{now_jst_str()}] チェック完了: {item.get('name')} "
        f"(対象 {len(snapshot)}件 / 在庫あり {in_stock_count}件)"
    )

    if is_test:
        if not webhook_url:
            print("DISCORD_WEBHOOK_URL が未設定のため送信をスキップします。", file=sys.stderr)
        else:
            payload = build_discord_payload(
                item,
                restocked=[],
                mention=mention,
                is_test=True,
                all_snapshot=snapshot,
            )
            send_discord_webhook(webhook_url, payload)
            print(f"[{now_jst_str()}] Discord にテスト通知を送信しました。")
        return []

    restocked: list[dict[str, Any]] = []
    for var_id, info in snapshot.items():
        was_in_stock = bool(prev_variations.get(var_id, {}).get("in_stock", False))
        if info["in_stock"] and not was_in_stock:
            restocked.append(info)

    if restocked:
        names = ", ".join(v["name"] for v in restocked)
        print(f"[{now_jst_str()}] 在庫復活を検知: {names}")
        if webhook_url:
            payload = build_discord_payload(item, restocked, mention=mention)
            send_discord_webhook(webhook_url, payload)
            print(f"[{now_jst_str()}] Discord へ通知を送信しました。")
        else:
            print(
                f"[{now_jst_str()}] 警告: DISCORD_WEBHOOK_URL が未設定のため通知できませんでした。",
                file=sys.stderr,
            )

    new_state = {
        "item_id": item_id,
        "updated_at": now_jst_str(),
        "variations": {
            var_id: {
                "name": info["name"],
                "in_stock": info["in_stock"],
            }
            for var_id, info in snapshot.items()
        },
    }
    save_state(state_path, new_state)
    return restocked


def main() -> int:
    parser = argparse.ArgumentParser(description="BOOTH 商品在庫監視 & Discord 通知ツール")
    parser.add_argument(
        "--item-id",
        default=os.getenv("BOOTH_ITEM_ID", DEFAULT_ITEM_ID),
        help=f"監視する BOOTH 商品 ID (デフォルト: {DEFAULT_ITEM_ID})",
    )
    parser.add_argument(
        "--targets",
        default=os.getenv("TARGET_VARIATIONS", ""),
        help="監視対象バリエーション（カンマ区切り、空で全バリエーション）",
    )
    parser.add_argument(
        "--state-file",
        default=os.getenv("STATE_FILE", DEFAULT_STATE_FILE),
        help=f"状態保存ファイルパス (デフォルト: {DEFAULT_STATE_FILE})",
    )
    parser.add_argument(
        "--interval",
        type=int,
        default=int(os.getenv("CHECK_INTERVAL", "30")),
        help="ループ実行時のチェック間隔（秒、デフォルト: 30）",
    )
    parser.add_argument(
        "--duration",
        type=int,
        default=int(os.getenv("RUN_DURATION", "0")),
        help="総実行時間（秒）。0=1回のみ、正の値=指定秒数ループ、-1=無限ループ",
    )
    parser.add_argument(
        "--test",
        action="store_true",
        help="現在の在庫状況を Discord にテスト送信する",
    )
    args = parser.parse_args()

    webhook_url = os.getenv("DISCORD_WEBHOOK_URL", "").strip()
    mention = os.getenv("DISCORD_MENTION", "").strip()
    filters = parse_target_filters(args.targets)
    state_path = Path(args.state_file)

    if args.test or args.duration == 0:
        check_once(
            item_id=args.item_id,
            filters=filters,
            state_path=state_path,
            webhook_url=webhook_url,
            mention=mention,
            is_test=args.test,
        )
        return 0

    start_monotonic = time.monotonic()
    interval = max(10, args.interval)
    print(
        f"[{now_jst_str()}] 監視ループ開始 "
        f"(item={args.item_id}, interval={interval}s, duration={args.duration}s)"
    )

    try:
        while True:
            try:
                check_once(
                    item_id=args.item_id,
                    filters=filters,
                    state_path=state_path,
                    webhook_url=webhook_url,
                    mention=mention,
                )
            except (urllib.error.URLError, TimeoutError, RuntimeError, json.JSONDecodeError) as exc:
                print(f"[{now_jst_str()}] チェック中にエラー発生（継続します）: {exc}", file=sys.stderr)

            if args.duration > 0:
                elapsed = time.monotonic() - start_monotonic
                remaining = args.duration - elapsed
                if remaining < interval:
                    print(f"[{now_jst_str()}] 所定の実行時間に達したため終了します。")
                    break

            time.sleep(interval)
    except KeyboardInterrupt:
        print(f"\n[{now_jst_str()}] 中断されました。")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
