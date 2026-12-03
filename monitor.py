#!/usr/bin/env python3
"""BOOTH 商品在庫監視 & Discord 通知スクリプト (複数商品対応)."""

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
DEFAULT_STATE_FILE = "state.json"
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)

# デフォルトの監視対象リスト
# filters が空リスト [] の場合は全バリエーションを監視します
DEFAULT_WATCH_ITEMS: list[dict[str, Any]] = [
    {"item_id": "6376654", "filters": []},  # moNa2 (全バリエーション)
    {"item_id": "7418837", "filters": ["カーリーメープル"]},  # moNa2 木製ケース (カーリーメープル)
]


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
    """filters が空なら全て対象。指定時は ID 完全一致または名前部分一致."""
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
        return {"items": {}}
    try:
        data = json.loads(state_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        print(f"[{now_jst_str()}] state読み込み失敗（初期化します）: {exc}", file=sys.stderr)
        return {"items": {}}

    # 旧形式（単一商品）の state.json との後方互換
    if "items" not in data and "item_id" in data and "variations" in data:
        return {
            "updated_at": data.get("updated_at"),
            "items": {
                str(data["item_id"]): {
                    "variations": data["variations"],
                }
            },
        }
    if "items" not in data or not isinstance(data["items"], dict):
        data["items"] = {}
    return data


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


def build_item_embed(
    item: dict[str, Any],
    restocked: list[dict[str, Any]],
    is_test: bool = False,
    all_snapshot: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """1商品分の Discord Embed を組み立てる."""
    item_name = item.get("name") or "BOOTH商品"
    item_url = item.get("url") or f"https://booth.pm/ja/items/{item.get('id', '')}"
    images = item.get("images") or []
    thumbnail_url = images[0].get("original") if images else None

    if is_test:
        lines = []
        for info in (all_snapshot or {}).values():
            icon = "🟢 在庫あり" if info["in_stock"] else "🔴 売り切れ"
            lines.append(f"• **{info['name']}** ({format_price(info['price'])}) — {icon}")
        description = "\n".join(lines) if lines else "監視対象バリエーションが見つかりませんでした。"
        embed: dict[str, Any] = {
            "title": f"🔔 [テスト通知] {item_name}",
            "url": item_url,
            "description": description,
            "color": 0x3498DB,
            "footer": {"text": f"確認時刻: {now_jst_str()}"},
        }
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

    if thumbnail_url:
        embed["thumbnail"] = {"url": thumbnail_url}
    return embed


def build_discord_payload(
    item: dict[str, Any],
    restocked: list[dict[str, Any]],
    mention: str = "",
    is_test: bool = False,
    all_snapshot: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """単一商品向けの Discord Webhook ペイロードを組み立てる."""
    item_name = item.get("name") or "BOOTH商品"
    embed = build_item_embed(item, restocked, is_test=is_test, all_snapshot=all_snapshot)
    if is_test:
        content = f"{mention} 在庫監視システムのテスト通知です。".strip()
    else:
        content = f"{mention} **{item_name}** の在庫が復活しました！".strip()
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


def check_items(
    watch_items: list[dict[str, Any]],
    state_path: Path,
    webhook_url: str,
    mention: str = "",
    is_test: bool = False,
) -> dict[str, list[dict[str, Any]]]:
    """指定された全監視対象を1回チェックし、商品IDごとの在庫復活リストを返す."""
    state = load_state(state_path)
    items_state: dict[str, Any] = state.setdefault("items", {})
    restocked_by_item: dict[str, list[dict[str, Any]]] = {}
    test_embeds: list[dict[str, Any]] = []
    state_dirty = False

    for target in watch_items:
        item_id = str(target["item_id"])
        filters = list(target.get("filters") or [])
        try:
            item = fetch_item_json(item_id)
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            print(
                f"[{now_jst_str()}] item={item_id} 取得エラー（スキップします）: {exc}",
                file=sys.stderr,
            )
            continue

        snapshot = extract_stock_snapshot(item, filters)
        in_stock_count = sum(1 for v in snapshot.values() if v["in_stock"])
        print(
            f"[{now_jst_str()}] チェック完了: {item.get('name')} (ID:{item_id}) "
            f"(対象 {len(snapshot)}件 / 在庫あり {in_stock_count}件)"
        )

        if is_test:
            test_embeds.append(
                build_item_embed(item, restocked=[], is_test=True, all_snapshot=snapshot)
            )
            continue

        prev_variations: dict[str, Any] = items_state.get(item_id, {}).get("variations", {})
        restocked: list[dict[str, Any]] = []
        for var_id, info in snapshot.items():
            was_in_stock = bool(prev_variations.get(var_id, {}).get("in_stock", False))
            if info["in_stock"] and not was_in_stock:
                restocked.append(info)

        if restocked:
            restocked_by_item[item_id] = restocked
            names = ", ".join(v["name"] for v in restocked)
            print(f"[{now_jst_str()}] 在庫復活を検知 ({item.get('name')}): {names}")
            if webhook_url:
                payload = build_discord_payload(item, restocked, mention=mention)
                send_discord_webhook(webhook_url, payload)
                print(f"[{now_jst_str()}] Discord へ通知を送信しました。")
            else:
                print(
                    f"[{now_jst_str()}] 警告: DISCORD_WEBHOOK_URL が未設定のため通知できませんでした。",
                    file=sys.stderr,
                )

        items_state[item_id] = {
            "name": item.get("name"),
            "variations": {
                var_id: {
                    "name": info["name"],
                    "in_stock": info["in_stock"],
                }
                for var_id, info in snapshot.items()
            },
        }
        state_dirty = True

    if is_test:
        if not webhook_url:
            print("DISCORD_WEBHOOK_URL が未設定のため送信をスキップします。", file=sys.stderr)
        elif test_embeds:
            payload = {
                "username": "BOOTH 在庫監視 Bot",
                "content": f"{mention} 在庫監視システムのテスト通知です。".strip(),
                "embeds": test_embeds[:10],
            }
            send_discord_webhook(webhook_url, payload)
            print(f"[{now_jst_str()}] Discord にテスト通知を送信しました（{len(test_embeds)}商品）。")
        return {}

    if state_dirty:
        state["updated_at"] = now_jst_str()
        save_state(state_path, state)

    return restocked_by_item


def check_once(
    item_id: str,
    filters: list[str],
    state_path: Path,
    webhook_url: str,
    mention: str = "",
    is_test: bool = False,
) -> list[dict[str, Any]]:
    """単一商品チェック用の互換ラッパー."""
    result = check_items(
        watch_items=[{"item_id": item_id, "filters": filters}],
        state_path=state_path,
        webhook_url=webhook_url,
        mention=mention,
        is_test=is_test,
    )
    return result.get(str(item_id), [])


def resolve_watch_items(item_id: str | None, targets: str | None) -> list[dict[str, Any]]:
    """引数・環境変数から監視対象リストを決定する."""
    if item_id:
        return [{"item_id": item_id, "filters": parse_target_filters(targets)}]
    # デフォルトリストを使用（TARGET_VARIATIONS が指定された場合は moNa2 側に適用）
    items = [dict(entry) for entry in DEFAULT_WATCH_ITEMS]
    extra_filters = parse_target_filters(targets)
    if extra_filters and items:
        items[0]["filters"] = extra_filters
    return items


def main() -> int:
    parser = argparse.ArgumentParser(description="BOOTH 商品在庫監視 & Discord 通知ツール")
    parser.add_argument(
        "--item-id",
        default=os.getenv("BOOTH_ITEM_ID", ""),
        help="単一商品のみ監視する場合の BOOTH 商品 ID（未指定でデフォルト全商品を監視）",
    )
    parser.add_argument(
        "--targets",
        default=os.getenv("TARGET_VARIATIONS", ""),
        help="監視対象バリエーション（カンマ区切り、空でデフォルト設定）",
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
    watch_items = resolve_watch_items(args.item_id.strip() or None, args.targets)
    state_path = Path(args.state_file)

    if args.test or args.duration == 0:
        check_items(
            watch_items=watch_items,
            state_path=state_path,
            webhook_url=webhook_url,
            mention=mention,
            is_test=args.test,
        )
        return 0

    start_monotonic = time.monotonic()
    interval = max(10, args.interval)
    item_ids_str = ", ".join(str(x["item_id"]) for x in watch_items)
    print(
        f"[{now_jst_str()}] 監視ループ開始 "
        f"(items=[{item_ids_str}], interval={interval}s, duration={args.duration}s)"
    )

    try:
        while True:
            try:
                check_items(
                    watch_items=watch_items,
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
