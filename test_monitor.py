#!/usr/bin/env python3
"""monitor.py のユニットテスト."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import monitor


def make_sample_item(in_stock_ids: set[int] | None = None, end_of_sale: bool = False) -> dict:
    in_stock_ids = in_stock_ids or set()
    variations_data = [
        (10761639, "ホワイト", 40000),
        (10761647, "ブラック", 40000),
        (10761646, "グレー", 40000),
        (12635999, "トラボ部品/キーキャップなし(ホワイト)", 30000),
        (12636011, "トラボ部品/キーキャップなし(ブラック)", 30000),
        (12636012, "トラボ部品/キーキャップなし(グレー)", 30000),
    ]
    return {
        "id": 6376654,
        "name": "moNa2",
        "url": "https://shakupan.booth.pm/items/6376654",
        "is_end_of_sale": end_of_sale,
        "is_sold_out": len(in_stock_ids) == 0,
        "images": [{"original": "https://example.com/mona2.jpg"}],
        "variations": [
            {
                "id": vid,
                "name": name,
                "price": price,
                "is_empty_stock": vid not in in_stock_ids,
                "is_waiting_on_arrival": False,
                "status": "in_stock" if vid in in_stock_ids else "restock_not_requested",
                "small_stock": None,
            }
            for vid, name, price in variations_data
        ],
    }


class TestMonitor(unittest.TestCase):
    def test_extract_all_variations(self) -> None:
        item = make_sample_item(in_stock_ids={10761639})
        snapshot = monitor.extract_stock_snapshot(item, filters=[])
        self.assertEqual(len(snapshot), 6)
        self.assertTrue(snapshot["10761639"]["in_stock"])
        self.assertFalse(snapshot["10761647"]["in_stock"])

    def test_extract_filtered_variations(self) -> None:
        item = make_sample_item(in_stock_ids={10761639, 10761647})
        snapshot = monitor.extract_stock_snapshot(item, filters=["ブラック"])
        self.assertEqual(len(snapshot), 2)
        self.assertIn("10761647", snapshot)
        self.assertIn("12636011", snapshot)

    def test_end_of_sale_is_not_in_stock(self) -> None:
        item = make_sample_item(in_stock_ids={10761639}, end_of_sale=True)
        snapshot = monitor.extract_stock_snapshot(item, filters=[])
        self.assertTrue(all(not v["in_stock"] for v in snapshot.values()))

    def test_restock_transition_and_deduplication(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            state_path = Path(tmpdir) / "state.json"

            # 1回目: 全売り切れ -> 通知なし
            with (
                mock.patch.object(monitor, "fetch_item_json", return_value=make_sample_item()),
                mock.patch.object(monitor, "send_discord_webhook") as mock_send,
            ):
                restocked = monitor.check_once(
                    "6376654", [], state_path, "https://discord.example/webhook"
                )
                self.assertEqual(restocked, [])
                mock_send.assert_not_called()

            # 2回目: ホワイトとブラックが在庫復活 -> 1回通知
            with (
                mock.patch.object(
                    monitor,
                    "fetch_item_json",
                    return_value=make_sample_item(in_stock_ids={10761639, 10761647}),
                ),
                mock.patch.object(monitor, "send_discord_webhook") as mock_send,
            ):
                restocked = monitor.check_once(
                    "6376654", [], state_path, "https://discord.example/webhook", mention="@everyone"
                )
                self.assertEqual(len(restocked), 2)
                mock_send.assert_called_once()
                payload = mock_send.call_args.args[1]
                self.assertIn("@everyone", payload["content"])
                self.assertIn("ホワイト", payload["embeds"][0]["description"])
                self.assertIn("ブラック", payload["embeds"][0]["description"])

            # 3回目: 在庫ありのまま変化なし -> 重複通知しない
            with (
                mock.patch.object(
                    monitor,
                    "fetch_item_json",
                    return_value=make_sample_item(in_stock_ids={10761639, 10761647}),
                ),
                mock.patch.object(monitor, "send_discord_webhook") as mock_send,
            ):
                restocked = monitor.check_once(
                    "6376654", [], state_path, "https://discord.example/webhook"
                )
                self.assertEqual(restocked, [])
                mock_send.assert_not_called()

            # 4回目: 一度売り切れに戻る
            with (
                mock.patch.object(monitor, "fetch_item_json", return_value=make_sample_item()),
                mock.patch.object(monitor, "send_discord_webhook") as mock_send,
            ):
                monitor.check_once("6376654", [], state_path, "https://discord.example/webhook")
                mock_send.assert_not_called()

            # 5回目: 再びグレーが復活 -> 再度通知される
            with (
                mock.patch.object(
                    monitor,
                    "fetch_item_json",
                    return_value=make_sample_item(in_stock_ids={10761646}),
                ),
                mock.patch.object(monitor, "send_discord_webhook") as mock_send,
            ):
                restocked = monitor.check_once(
                    "6376654", [], state_path, "https://discord.example/webhook"
                )
                self.assertEqual(len(restocked), 1)
                self.assertEqual(restocked[0]["name"], "グレー")
                mock_send.assert_called_once()

    def test_test_notification_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            state_path = Path(tmpdir) / "state.json"
            with (
                mock.patch.object(monitor, "fetch_item_json", return_value=make_sample_item()),
                mock.patch.object(monitor, "send_discord_webhook") as mock_send,
            ):
                monitor.check_once(
                    "6376654",
                    [],
                    state_path,
                    "https://discord.example/webhook",
                    is_test=True,
                )
                mock_send.assert_called_once()
                payload = mock_send.call_args.args[1]
                self.assertIn("テスト通知", payload["embeds"][0]["title"])
                self.assertIn("売り切れ", payload["embeds"][0]["description"])
                # テスト通知では state.json を書き換えない
                self.assertFalse(state_path.exists())

    def test_multi_item_watch_with_curly_maple_filter(self) -> None:
        def make_case_item(in_stock_ids: set[int] | None = None) -> dict:
            in_stock_ids = in_stock_ids or set()
            return {
                "id": 7418837,
                "name": "moNa2 木製ケース",
                "url": "https://kinoya.booth.pm/items/7418837",
                "is_end_of_sale": False,
                "is_sold_out": len(in_stock_ids) == 0,
                "images": [{"original": "https://example.com/case.jpg"}],
                "variations": [
                    {
                        "id": 12420419,
                        "name": "ウォールナット",
                        "price": 28000,
                        "is_empty_stock": 12420419 not in in_stock_ids,
                        "is_waiting_on_arrival": False,
                        "status": "restock_not_requested",
                        "small_stock": None,
                    },
                    {
                        "id": 13648203,
                        "name": "カーリーメープル",
                        "price": 28000,
                        "is_empty_stock": 13648203 not in in_stock_ids,
                        "is_waiting_on_arrival": False,
                        "status": "restock_not_requested",
                        "small_stock": None,
                    },
                ],
            }

        with tempfile.TemporaryDirectory() as tmpdir:
            state_path = Path(tmpdir) / "state.json"

            # ウォールナットだけ在庫あり -> 対象外なので通知されない
            def fake_fetch_walnut_only(item_id: str) -> dict:
                if item_id == "6376654":
                    return make_sample_item()
                return make_case_item(in_stock_ids={12420419})

            with (
                mock.patch.object(monitor, "fetch_item_json", side_effect=fake_fetch_walnut_only),
                mock.patch.object(monitor, "send_discord_webhook") as mock_send,
            ):
                res = monitor.check_items(
                    monitor.DEFAULT_WATCH_ITEMS, state_path, "https://discord.example/webhook"
                )
                self.assertEqual(res, {})
                mock_send.assert_not_called()

            # カーリーメープルが復活 -> 通知される
            def fake_fetch_curly_maple(item_id: str) -> dict:
                if item_id == "6376654":
                    return make_sample_item()
                return make_case_item(in_stock_ids={13648203})

            with (
                mock.patch.object(monitor, "fetch_item_json", side_effect=fake_fetch_curly_maple),
                mock.patch.object(monitor, "send_discord_webhook") as mock_send,
            ):
                res = monitor.check_items(
                    monitor.DEFAULT_WATCH_ITEMS, state_path, "https://discord.example/webhook"
                )
                self.assertIn("7418837", res)
                self.assertEqual(res["7418837"][0]["name"], "カーリーメープル")
                mock_send.assert_called_once()
                payload = mock_send.call_args.args[1]
                self.assertIn("moNa2 木製ケース", payload["embeds"][0]["title"])
                self.assertIn("カーリーメープル", payload["embeds"][0]["description"])

            # テスト通知では2商品分の Embed が送られる
            with (
                mock.patch.object(monitor, "fetch_item_json", side_effect=fake_fetch_curly_maple),
                mock.patch.object(monitor, "send_discord_webhook") as mock_send,
            ):
                monitor.check_items(
                    monitor.DEFAULT_WATCH_ITEMS,
                    state_path,
                    "https://discord.example/webhook",
                    is_test=True,
                )
                mock_send.assert_called_once()
                payload = mock_send.call_args.args[1]
                self.assertEqual(len(payload["embeds"]), 2)


if __name__ == "__main__":
    unittest.main()
