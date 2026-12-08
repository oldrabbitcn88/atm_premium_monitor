# -*- coding: utf-8 -*-
"""备兑覆盖比率引擎与持仓解析的单元测试

测试数据为合成样本（tests/fixtures/sample_holdings_3419.csv），
按 Global X 香港持仓文件的常见列名/格式构造，不是真实基金持仓。
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backend.coverage import (  # noqa: E402
    BUCKET_CALL_SHORT, BUCKET_CASH, BUCKET_EQUITY, BUCKET_FUT_LONG, BUCKET_INDEX_ETF,
    bs_call_delta, classify, compute_coverage, hsi_option_expiry, multiplier_for,
    parse_expiry, parse_strike,
)
from backend.data.globalx_adapter import (  # noqa: E402
    load_local_file, map_column, parse_csv_text, parse_number,
)

FIXTURE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                       "fixtures", "sample_holdings_3419.csv")

# 合成样本的预期分母构成
EQUITY_MV = 6205000 + 8856000 + 4000000      # 19,061,000
ETF_MV = 5200000
FUT_NOTIONAL = 3 * 26100.0 * 50              # 3,915,000（张数×期货价×乘数，不是表里的 MV）
LONG_EQUIV = EQUITY_MV + ETF_MV + FUT_NOTIONAL
IDX = 26000.0


class TestBnyCashClassification(unittest.TestCase):
    def test_only_verified_share_classes_are_cash(self):
        row = {"name": "BNYM-USD LIQ-ADVANT", "market_value": 78.4, "quantity": 10}
        for ticker in ("DRELIQP ID", "DREUSTP ID"):
            self.assertEqual(classify(dict(row, ticker=ticker)), BUCKET_CASH)
        self.assertNotEqual(classify(dict(row, ticker="DRELIQH ID")), BUCKET_CASH)


class TestColumnMapping(unittest.TestCase):
    def test_aliases_en_and_zh(self):
        self.assertEqual(map_column("Market Value (HKD)"), "market_value")
        self.assertEqual(map_column("No. of Shares"), "quantity")
        self.assertEqual(map_column("Weight (%)"), "weight")
        self.assertEqual(map_column("持倉量"), "quantity")
        self.assertEqual(map_column("證券名稱"), "name")
        self.assertEqual(map_column("市值（港元）"), "market_value")
        self.assertIsNone(map_column("Totally Unknown Column"))

    def test_parse_number(self):
        self.assertEqual(parse_number("1,234.5"), 1234.5)
        self.assertEqual(parse_number("(1,102,500)"), -1102500.0)
        self.assertAlmostEqual(parse_number("22.02%"), 0.2202)
        self.assertIsNone(parse_number("—"))
        self.assertIsNone(parse_number(""))
        self.assertEqual(parse_number("HK$ 98.40"), 98.40)
        self.assertEqual(parse_number("港元 $3,177,982,033.03"), 3177982033.03)


class TestContractParsing(unittest.TestCase):
    def test_strike(self):
        self.assertEqual(parse_strike("HANG SENG INDEX CALL OPTION NOV26 C26400"), 26400)
        self.assertEqual(parse_strike("HSI 11/27/26 C26,000"), 26000)
        self.assertEqual(parse_strike("HSIX6C25800"), 25800)
        self.assertIsNone(parse_strike("TENCENT HOLDINGS LTD"))

    def test_expiry(self):
        # 2026-11 最后营业日 11/30(一)，倒数第二个营业日 11/27(五)
        self.assertEqual(hsi_option_expiry(2026, 11).isoformat(), "2026-11-27")
        self.assertEqual(parse_expiry("HSI CALL NOV26 C26400").isoformat(), "2026-11-27")
        self.assertEqual(parse_expiry("HSI 11/27/26 C26000").isoformat(), "2026-11-27")
        self.assertEqual(parse_expiry("option expiring 2026-11-27").isoformat(), "2026-11-27")

    def test_multiplier(self):
        self.assertEqual(multiplier_for("HANG SENG INDEX FUTURE NOV26"), 50.0)
        self.assertEqual(multiplier_for("MINI HANG SENG INDEX FUT MHIX6"), 10.0)
        self.assertEqual(multiplier_for("HSCEI FUTURE HHIX6"), 50.0)


class TestClassify(unittest.TestCase):
    def test_buckets(self):
        self.assertEqual(classify({"name": "TENCENT HOLDINGS LTD", "ticker": "700",
                                   "market_value": 1.0}), BUCKET_EQUITY)
        self.assertEqual(classify({"name": "TRACKER FUND OF HONG KONG", "ticker": "2800",
                                   "market_value": 1.0}), BUCKET_INDEX_ETF)
        self.assertEqual(classify({"name": "HANG SENG INDEX FUTURE NOV26",
                                   "asset_class": "Futures", "quantity": 3}), BUCKET_FUT_LONG)
        self.assertEqual(classify({"name": "HANG SENG INDEX CALL OPTION NOV26 C26400",
                                   "asset_class": "Options", "quantity": -21}), BUCKET_CALL_SHORT)
        self.assertEqual(classify({"name": "CASH AND CASH EQUIVALENTS",
                                   "market_value": 1.0}), BUCKET_CASH)

    def test_written_flag_without_negative_qty(self):
        """有些持仓表不给负号，而是在类别里写 Written/賣出"""
        self.assertEqual(classify({"name": "HSI CALL NOV26 C26400",
                                   "asset_class": "Written Options", "quantity": 21}),
                         BUCKET_CALL_SHORT)


class TestCoverage(unittest.TestCase):
    def setUp(self):
        self.snap = load_local_file(FIXTURE, code="3419")

    def test_fixture_parses(self):
        self.assertEqual(self.snap["as_of"], "2026-10-31")   # 文件里的 As of 31/10/2026
        self.assertEqual(self.snap["n_rows"], 7)
        self.assertEqual(self.snap["fund"], "3419.HK")

    def test_denominator_uses_futures_notional_not_market_value(self):
        r = compute_coverage(self.snap, index_level=IDX)
        self.assertAlmostEqual(r["equity_mv"], EQUITY_MV, places=2)
        self.assertAlmostEqual(r["index_etf_mv"], ETF_MV, places=2)
        # 表里期货 MV 只有 15,000（浮动盈亏），名义必须是 3,915,000
        self.assertAlmostEqual(r["futures_notional"], FUT_NOTIONAL, places=2)
        self.assertAlmostEqual(r["long_index_equiv"], LONG_EQUIV, places=2)

    def test_short_call_not_in_denominator(self):
        r = compute_coverage(self.snap, index_level=IDX)
        self.assertLess(r["short_call_mv"], 0)              # 卖出期权是负债
        self.assertNotIn("short", str(r["long_index_equiv"]))
        self.assertAlmostEqual(r["long_index_equiv"], LONG_EQUIV, places=2)

    def test_coverage_ratios(self):
        r = compute_coverage(self.snap, index_level=IDX)
        self.assertEqual(r["short_call_contracts"], 21)
        self.assertAlmostEqual(r["short_call_spot_notional"], 21 * IDX * 50, places=2)
        self.assertAlmostEqual(r["coverage_spot"], 21 * IDX * 50 / LONG_EQUIV, places=6)
        self.assertAlmostEqual(r["coverage_strike"], 21 * 26400 * 50 / LONG_EQUIV, places=6)
        # 价外，故行权价口径 > 现货口径 > delta 口径
        self.assertGreater(r["coverage_strike"], r["coverage_spot"])
        self.assertGreater(r["coverage_spot"], r["coverage_delta_est"])
        self.assertGreater(r["coverage_delta_est"], 0)

    def test_option_structure_fields(self):
        r = compute_coverage(self.snap, index_level=IDX)
        self.assertAlmostEqual(r["wavg_strike"], 26400.0, places=2)
        self.assertAlmostEqual(r["wavg_moneyness"], 26400.0 / IDX - 1.0, places=6)
        self.assertAlmostEqual(r["wavg_dte"], 27.0, places=2)   # 10-31 → 11-27
        self.assertEqual(r["n_call_legs"], 1)
        self.assertEqual(r["n_future_legs"], 1)

    def test_index_level_fallback_to_futures_price(self):
        """不给点位时退化用期货价近似，并留告警"""
        r = compute_coverage(self.snap)
        self.assertEqual(r["index_level_source"], "futures_price_proxy")
        self.assertAlmostEqual(r["index_level"], 26100.0, places=2)
        self.assertTrue(any("期货价格近似" in w for w in r["warnings"]))

    def test_strike_coverage_degrades_when_strike_unknown(self):
        snap = {"as_of": "2026-10-31", "rows": [
            {"name": "TENCENT", "ticker": "700", "market_value": 1000000.0},
            {"name": "HSI CALL OPTION (OTC)", "asset_class": "Options", "quantity": -1},
        ]}
        r = compute_coverage(snap, index_level=IDX)
        self.assertIsNone(r["coverage_strike"])              # 行权价解析不出 → 该口径缺失
        self.assertIsNotNone(r["coverage_spot"])             # 现货口径仍可算
        self.assertTrue(any("行权价解析失败" in w for w in r["warnings"]))

    def test_long_call_offsets_short(self):
        """买入认购（展期/价差腿）应抵减覆盖"""
        snap = {"as_of": "2026-10-31", "rows": [
            {"name": "TENCENT", "ticker": "700", "market_value": 1300000.0},
            {"name": "HSI CALL NOV26 C26400", "asset_class": "Options", "quantity": -2},
            {"name": "HSI CALL NOV26 C27000", "asset_class": "Options", "quantity": 1},
        ]}
        r = compute_coverage(snap, index_level=IDX)
        self.assertEqual(r["short_call_contracts"], 1)
        self.assertAlmostEqual(r["coverage_spot"], 1 * IDX * 50 / 1300000.0, places=6)

    def test_mini_future_multiplier(self):
        snap = {"as_of": "2026-10-31", "rows": [
            {"name": "MINI HANG SENG INDEX FUTURE MHIX6", "asset_class": "Futures",
             "quantity": 10, "price": 26100.0},
        ]}
        r = compute_coverage(snap, index_level=IDX)
        self.assertAlmostEqual(r["futures_notional"], 10 * 26100.0 * 10, places=2)

    def test_short_future_warns(self):
        snap = {"as_of": "2026-10-31", "rows": [
            {"name": "HANG SENG INDEX FUTURE NOV26", "asset_class": "Futures",
             "quantity": -3, "price": 26100.0},
        ]}
        r = compute_coverage(snap, index_level=IDX)
        self.assertTrue(any("期货空头" in w for w in r["warnings"]))
        self.assertAlmostEqual(r["futures_notional"], -3 * 26100.0 * 50, places=2)


class TestDelta(unittest.TestCase):
    def test_bs_delta_monotonic_and_bounded(self):
        atm = bs_call_delta(26000, 26000, 30, 0.20)
        otm = bs_call_delta(26000, 27000, 30, 0.20)
        itm = bs_call_delta(26000, 25000, 30, 0.20)
        self.assertTrue(0 < otm < atm < itm < 1)
        self.assertAlmostEqual(atm, 0.52, places=1)

    def test_expired(self):
        self.assertEqual(bs_call_delta(26000, 25000, 0, 0.2), 1.0)
        self.assertEqual(bs_call_delta(26000, 27000, 0, 0.2), 0.0)


class TestCsvRobustness(unittest.TestCase):
    def test_header_not_on_first_row(self):
        text = ("Some Fund Title\nAs of 31/10/2026\n\n"
                "Security Name,Ticker,Quantity,Market Value\n"
                "TENCENT,700,100,62050\n")
        rows = parse_csv_text(text)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["name"], "TENCENT")
        self.assertEqual(rows[0]["market_value"], 62050.0)

    def test_semicolon_delimiter(self):
        text = "Name;Ticker;Quantity;Market Value\nHSBC;5;100;9840\nTENCENT;700;10;6205\n"
        rows = parse_csv_text(text)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1]["ticker"], "700")


if __name__ == "__main__":
    unittest.main(verbosity=2)


class TestOtherFormats(unittest.TestCase):
    """官网真实接口可能返回 JSON / HTML 表格 / XLSX，解析路径都要通"""

    def test_json_payload(self):
        from backend.data.globalx_adapter import parse_payload
        payload = ('{"data":{"asOfDate":"2026-10-31","holdings":['
                   '{"securityName":"TENCENT HOLDINGS LTD","ticker":"700","quantity":10000,'
                   '"marketValue":6205000,"weight":22.02,"assetClass":"Equity"},'
                   '{"securityName":"HANG SENG INDEX FUTURE NOV26","ticker":"HSIX6","quantity":3,'
                   '"price":26100,"marketValue":15000,"assetClass":"Futures"},'
                   '{"securityName":"HSI CALL NOV26 C26400","ticker":"HSIX6C26400","quantity":-21,'
                   '"marketValue":-1102500,"assetClass":"Options"}]}}')
        rows = parse_payload(payload.encode("utf-8"), "application/json", "x.json")
        self.assertEqual(len(rows), 3)
        r = compute_coverage({"as_of": "2026-10-31", "rows": rows}, index_level=IDX)
        self.assertAlmostEqual(r["futures_notional"], 3 * 26100 * 50, places=2)
        self.assertEqual(r["short_call_contracts"], 21)
        self.assertIsNotNone(r["coverage_spot"])

    def test_html_table_payload(self):
        from backend.data.globalx_adapter import parse_payload
        html = """<html><body><p>As of 31/10/2026</p><table>
        <tr><th>Security Name</th><th>Ticker</th><th>No. of Shares</th><th>Market Value (HKD)</th></tr>
        <tr><td>TENCENT HOLDINGS LTD</td><td>700</td><td>10,000</td><td>6,205,000</td></tr>
        <tr><td>HSBC HOLDINGS PLC</td><td>5</td><td>90,000</td><td>8,856,000</td></tr>
        <tr><td>HSI CALL OPTION NOV26 C26400</td><td>HSIX6C26400</td><td>-21</td><td>(1,102,500)</td></tr>
        </table></body></html>"""
        rows = parse_payload(html, "text/html", "fund.html")
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]["market_value"], 6205000.0)
        self.assertEqual(rows[2]["quantity"], -21.0)

    def test_as_of_from_html(self):
        from backend.data.globalx_adapter import guess_as_of
        self.assertEqual(guess_as_of("<p>Holdings as of 31/10/2026</p>"), "2026-10-31")
        self.assertEqual(guess_as_of("持倉截至 2026-10-31"), "2026-10-31")
        self.assertEqual(guess_as_of("數據日期：2026/10/31"), "2026-10-31")

    @unittest.skipUnless(__import__("importlib").util.find_spec("openpyxl"), "需要 openpyxl")
    def test_xlsx_payload(self):
        import io
        from openpyxl import Workbook
        from backend.data.globalx_adapter import parse_payload, xlsx_text_preview
        wb = Workbook()
        ws = wb.active
        ws.append(["Global X HSI Covered Call Active ETF"])
        ws.append(["As of 31/10/2026"])
        ws.append([])
        ws.append(["Security Name", "Ticker", "Quantity", "Price", "Market Value (HKD)"])
        ws.append(["TENCENT HOLDINGS LTD", "700", 10000, 620.5, 6205000])
        ws.append(["HANG SENG INDEX FUTURE NOV26", "HSIX6", 3, 26100, 15000])
        ws.append(["HSI CALL NOV26 C26400", "HSIX6C26400", -21, 1050, -1102500])
        buf = io.BytesIO()
        wb.save(buf)
        data = buf.getvalue()
        rows = parse_payload(data, "", "h.xlsx")
        self.assertEqual(len(rows), 3)
        self.assertEqual(guess_as_of_safe(xlsx_text_preview(data)), "2026-10-31")
        r = compute_coverage({"as_of": "2026-10-31", "rows": rows}, index_level=IDX)
        self.assertAlmostEqual(r["futures_notional"], 3 * 26100 * 50, places=2)


def guess_as_of_safe(text):
    from backend.data.globalx_adapter import guess_as_of
    return guess_as_of(text)


# ---------- 用官网真实披露数据做的回归测试（2026-10-29） ----------

REAL_OPTION_HTML = """<table>
<tr><th>期權持倉</th><th>名義敞口</th><th>名義敞口佔資產淨值比例 (%)</th><th>行權</th>
<th>行權前的可能溢價</th><th>到期日</th><th>到期日前的天數</th><th>指數價格</th></tr>
<tr><td>Short HSI WEEKLY OPTI 23,550 Call Option</td><td>HKD$-3,076,459,100.00</td>
<td>-97.35%</td><td>23,550</td><td>2.58%</td><td>10/30/2026</td><td>1</td><td>22,959</td></tr>
</table>"""

REAL_TOP10 = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                          "fixtures", "real_top10_3419_20261029.csv")


class TestRealWebsiteData(unittest.TestCase):
    """官网 2026-10-29 实际披露的期权持仓表与每日持股列名"""

    def test_option_table_parsed(self):
        from backend.data.globalx_adapter import parse_option_table
        o = parse_option_table(REAL_OPTION_HTML)[0]
        self.assertEqual(o["notional"], -3076459100.0)       # "HKD$-3,076,459,100.00"
        self.assertAlmostEqual(o["notional_pct_nav"], -0.9735, places=6)
        self.assertEqual(o["strike"], 23550.0)
        self.assertEqual(o["index_price"], 22959.0)
        self.assertAlmostEqual(o["premium_pct"], 0.0258, places=6)
        self.assertEqual(o["dte"], 1.0)

    def test_official_notional_uses_spot_times_50(self):
        """官网名義敞口 = 张数 × 现货指数 × 50，和本仓库的现货口径一致"""
        from backend.data.globalx_adapter import parse_option_table, option_table_to_rows
        o = parse_option_table(REAL_OPTION_HTML)[0]
        contracts = round(abs(o["notional"]) / (o["index_price"] * 50))
        self.assertEqual(contracts, 2680)
        # 反算回去应当还原官网数字（指数价格被官网四舍五入到整数，故留 0.01% 容差）
        implied_idx = abs(o["notional"]) / (contracts * 50)
        self.assertAlmostEqual(implied_idx, o["index_price"], delta=1.0)
        rows = option_table_to_rows([o])
        self.assertEqual(rows[0]["quantity"], -2680)
        self.assertEqual(rows[0]["strike"], 23550.0)
        self.assertEqual(rows[0]["expiry"], "2026-10-30")    # 10/30/2026 美式月/日/年

    def test_implied_nav(self):
        from backend.data.globalx_adapter import parse_option_table
        o = parse_option_table(REAL_OPTION_HTML)[0]
        nav = abs(o["notional"]) / abs(o["notional_pct_nav"])
        self.assertAlmostEqual(nav / 1e8, 31.60, places=1)   # 约 31.6 亿港元

    def test_short_weekly_option_classified(self):
        name = "Short HSI WEEKLY OPTI 23,550 Call Option"
        self.assertEqual(classify({"name": name, "asset_class": "Options"}), BUCKET_CALL_SHORT)
        self.assertEqual(parse_strike(name), 23550.0)
        self.assertEqual(multiplier_for(name), 50.0)         # 恒指，非小型恒指

    def test_real_holdings_columns(self):
        """官网每日持股的繁体列名要能映射上"""
        snap = load_local_file(REAL_TOP10, code="3419")
        self.assertEqual(snap["as_of"], "2026-10-29")
        self.assertEqual(snap["n_rows"], 10)
        rows = {r["name"]: r for r in snap["rows"]}
        t = rows["騰訊"]
        self.assertEqual(t["ticker"], "700 HK")
        self.assertEqual(t["price"], 377.6)
        self.assertEqual(t["quantity"], 416324.0)
        self.assertEqual(t["market_value"], 157203942.40)
        self.assertAlmostEqual(t["weight"], 4.97, places=2)
        self.assertEqual(t["bucket"], BUCKET_EQUITY)

    def test_attach_option_table_merges_legs(self):
        """每日持股 CSV 里没有期权腿，必须靠页面期权表补上，否则分子是空的"""
        from backend.data.globalx_adapter import attach_option_table
        snap = load_local_file(REAL_TOP10, code="3419")
        self.assertIsNone(compute_coverage(snap)["coverage_spot"])   # 合并前：算不出
        attach_option_table(snap, REAL_OPTION_HTML)
        self.assertEqual(snap["index_level"], 22959.0)               # 官网给的点位
        r = compute_coverage(snap)
        self.assertEqual(r["short_call_contracts"], 2680)
        self.assertAlmostEqual(r["official_coverage_pct_nav"], 0.9735, places=6)
        self.assertAlmostEqual(r["nav_implied"] / 1e8, 31.60, places=1)
        self.assertIsNotNone(r["coverage_spot"])


class TestUrlTemplate(unittest.TestCase):
    def test_derive_from_real_filename(self):
        from backend.data.globalx_adapter import derive_url_template, expand_template
        import datetime as dt
        url = "https://www.globalxetfs.com.hk/x/y/3419_full_holdings_20261029.csv"
        tpl, as_of = derive_url_template(url)
        self.assertEqual(as_of, "2026-10-29")
        self.assertTrue(tpl.endswith("3419_full_holdings_{date}.csv"))
        self.assertEqual(expand_template(tpl, dt.date(2024, 3, 1)),
                         "https://www.globalxetfs.com.hk/x/y/3419_full_holdings_20240301.csv")

    def test_no_date_in_url(self):
        from backend.data.globalx_adapter import derive_url_template
        self.assertEqual(derive_url_template("https://x.hk/holdings.csv"), (None, None))


class TestCompletenessGuard(unittest.TestCase):
    """只拿到前十大持股时，分母不完整，必须告警而不是默默给个虚高的数"""

    def test_partial_holdings_warns(self):
        from backend.data.globalx_adapter import attach_option_table
        snap = load_local_file(REAL_TOP10, code="3419")
        attach_option_table(snap, REAL_OPTION_HTML)
        r = compute_coverage(snap)
        self.assertLess(r["long_vs_nav"], 0.4)               # 前十大仅约 33% NAV
        self.assertTrue(any("持仓不完整" in w for w in r["warnings"]))
        self.assertTrue(any("偏离正常区间" in w for w in r["warnings"]))
        # 官方口径不受分母不完整影响，仍然可信
        self.assertAlmostEqual(r["official_coverage_pct_nav"], 0.9735, places=6)


# ---------- 2026-11-15 首次在 GitHub Actions 上实抓官网后暴露的问题 ----------

REAL_PAGE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         "fixtures", "real_page_3419_20261112.json")


class TestRealPageRegressions(unittest.TestCase):
    def test_as_of_chinese_date_near_holdings_heading(self):
        """官网写法是「截至2026年11月12日」；页面上别处的「截至」（业绩等）不能抢先"""
        from backend.data.globalx_adapter import guess_as_of
        html = ("<div>累積表現 截至2026年10月31日</div>"
                "<h2>每日持股</h2><span class='d'>截至</span><span>2026年11月12日</span>")
        self.assertEqual(guess_as_of(html), "2026-11-12")
        self.assertEqual(guess_as_of("<p>截至2026年11月12日</p>"), "2026-11-12")

    def test_as_of_from_option_table(self):
        from backend.data.globalx_adapter import as_of_from_option_table
        self.assertEqual(as_of_from_option_table([{"expiry": "11/13/2026", "dte": 1.0}]), "2026-11-12")
        self.assertEqual(as_of_from_option_table([{"expiry": "10/30/2026", "dte": 1}]), "2026-10-29")

    def test_attach_fills_missing_as_of_and_official_index(self):
        from backend.data.globalx_adapter import attach_option_table
        html = REAL_OPTION_HTML
        snap = {"as_of": None, "rows": [{"name": "騰訊", "ticker": "700 HK", "market_value": 1.0}]}
        attach_option_table(snap, html)
        self.assertEqual(snap["as_of"], "2026-10-29")
        self.assertEqual(snap["index_level"], 22959.0)

    def test_real_page_snapshot(self):
        """与独立仓库 oldrabbitcn88/3419-covered-call-monitor 的 2026-11-12 结果逐项对账"""
        import json as _json
        snap = _json.load(open(REAL_PAGE, encoding="utf-8"))
        snap["index_level"] = 24008.55                                 # 期權詳情：恒生指數收市價
        r = compute_coverage(snap)
        self.assertEqual(r["bucket_counts"], {"EQUITY": 95, "FUTURE_LONG": 1, "CASH": 1, "CALL_SHORT": 1})
        self.assertAlmostEqual(r["equity_mv"], 2154831706.83, places=2)      # 不含 3137 货币基金
        self.assertAlmostEqual(r["futures_notional"], 1073284000.0, places=2)  # 895 张 × 23,984 × 50
        self.assertAlmostEqual(r["short_call_spot_notional"], 3209943135.0, places=0)
        self.assertAlmostEqual(r["coverage_spot"], 0.994371, places=6)       # 对方仓库 99.4371%
        self.assertEqual(r["short_call_contracts"], 2674)
        self.assertAlmostEqual(r["official_coverage_pct_nav"], 1.0099, places=4)
        self.assertEqual(r["wavg_dte"], 1.0)
        self.assertFalse(any("持仓不完整" in w for w in r["warnings"]))

    def test_stale_bucket_in_archive_is_ignored(self):
        """旧存档里期货行被错记成 EQUITY：重算时必须按新规则重新分类"""
        import json as _json
        snap = _json.load(open(REAL_PAGE, encoding="utf-8"))
        for row in snap["rows"]:
            row["bucket"] = "EQUITY"
        r = compute_coverage(snap, index_level=24008.55)
        self.assertAlmostEqual(r["futures_notional"], 1073284000.0, places=2)

    def test_bloomberg_futures_codes_and_money_market(self):
        from backend.coverage import BUCKET_FUT_LONG, BUCKET_CASH
        self.assertEqual(classify({"name": "HANG SENG IDX FUT 11/27/26", "ticker": "HIX6",
                                   "quantity": 895, "price": 23984.0}), BUCKET_FUT_LONG)
        self.assertEqual(multiplier_for("HANG SENG IDX FUT 11/27/26 HIX6"), 50.0)
        self.assertEqual(multiplier_for("HSCEI FUT HCX6"), 50.0)
        self.assertEqual(classify({"name": "Global X 美元貨幣市場ETF", "ticker": "3137 HK",
                                   "market_value": 1.0}), BUCKET_CASH)
        self.assertEqual(classify({"name": "領展房地產投資信託基金", "ticker": "823 HK",
                                   "market_value": 1.0}), BUCKET_EQUITY)

    def test_negative_dte_warns(self):
        snap = {"as_of": "2026-11-15", "rows": [
            {"name": "TENCENT", "ticker": "700", "market_value": 1e6},
            {"name": "CALL HSI WEEKLY OPTIONS 11/13/26 24800", "quantity": -1}]}
        r = compute_coverage(snap, index_level=24000)
        self.assertTrue(any("as_of 很可能记错" in w for w in r["warnings"]))


class TestFetchCli(unittest.TestCase):
    """fetch 子命令：--hsi auto 不覆盖官网点位；缺 as_of 拒绝存档"""

    def _run(self, snap, argv_extra=()):
        import tempfile, json as _json
        from unittest import mock
        from backend.tools import gx_coverage as cli
        d = tempfile.mkdtemp()
        fake = mock.Mock()
        fake.return_value.fetch_holdings.return_value = snap
        with mock.patch.object(cli.gx, "GlobalXAdapter", fake), \
             mock.patch.object(cli, "fetch_index_close", return_value=23637.6) as fic:
            cli.main(["--data-dir", d, "--hsi", "auto", *argv_extra, "fetch"])
        raw = os.path.join(d, "raw")
        files = os.listdir(raw) if os.path.isdir(raw) else []
        return files, (_json.load(open(os.path.join(raw, files[0]))) if files else None), fic

    def _snap(self, **kw):
        base = {"fund": "3419.HK", "as_of": "2026-11-12", "index_level": 24009.0, "n_rows": 1,
                "source_url": "https://www.globalxetfs.com.hk/zh-hant/funds/covered-call-etf/",
                "rows": [{"name": "騰訊", "ticker": "700 HK", "market_value": 1.0}]}
        base.update(kw)
        return base

    def test_auto_does_not_override_official_index(self):
        files, saved, fic = self._run(self._snap())
        self.assertEqual(files, ["2026-11-12.json"])
        self.assertEqual(saved["index_level"], 24009.0)
        fic.assert_not_called()

    def test_auto_fills_when_page_has_no_index(self):
        _f, saved, fic = self._run(self._snap(index_level=None))
        self.assertEqual(saved["index_level"], 23637.6)
        fic.assert_called_once()

    def test_missing_as_of_refuses_to_archive(self):
        with self.assertRaises(SystemExit):
            self._run(self._snap(as_of=None))


class TestFundFacts(unittest.TestCase):
    """官网「期權詳情」键值表与资产配置表（结构照 2026-11-12 实抓页面）"""

    HTML = ("<table><tr><th>上市交易所</th><th>香港交易所</th></tr>"
            "<tr><td>總資產淨值</td><td>港元 $3,177,982,033.03</td></tr></table>"   # 交易資料：上市类别
            "<table><tr><th>總資產淨值(以港元計算)</th><th>HKD 3,178,362,136.84</th></tr>"
            "<tr><td>恒生指數收市價</td><td>24,008.55</td></tr></table>"
            "<table><tr><th>&nbsp;</th><th>&nbsp;</th><th>比率 (%)</th></tr>"
            "<tr><td></td><td>現金</td><td>32.0</td></tr>"
            "<tr><td></td><td>金融</td><td>30.1</td></tr></table>")

    def test_parse(self):
        from backend.data.globalx_adapter import parse_fund_facts
        f = parse_fund_facts(self.HTML)
        self.assertAlmostEqual(f["nav_total"], 3178362136.84, places=2)   # 取全基金口径，非上市类别
        self.assertAlmostEqual(f["index_close"], 24008.55, places=2)
        self.assertAlmostEqual(f["cash_pct"], 0.32, places=6)

    def test_precise_index_close_preferred(self):
        import json as _json
        from backend.data.globalx_adapter import attach_option_table
        snap = _json.load(open(REAL_PAGE, encoding="utf-8"))
        snap.pop("option_table")
        opt_html = REAL_OPTION_HTML.replace("22,959", "24,009")
        attach_option_table(snap, self.HTML + opt_html)
        self.assertEqual(snap["index_level"], 24008.55)       # 精确收市价，而非期权表的 24,009
        r = compute_coverage(snap)
        self.assertAlmostEqual(r["nav_total"], 3178362136.84, places=2)
        self.assertAlmostEqual(r["long_vs_nav"], 3228115706.83 / 3178362136.84, places=6)
        self.assertAlmostEqual(r["coverage_spot"], 0.994371, places=6)


class TestEnglishPageFormat(unittest.TestCase):
    """英文版页面/CSV（3419-covered-call-monitor 仓库所存格式，2026-11-12 摘录）"""

    CSV = ("﻿Name of Securities,Exchange Ticker,Exchange,Market Price (in HKD),"
           "Number of Shares Held,Market Value (in HKD),Net Assets (%)\n"
           'TENCENT HOLDINGS,700 HK,Hong Kong,398.8,"411,640","164,162,032.00",5.16\n'
           'GLOBAL X USD MM ETF,3137 HK,Hong Kong,1145,"48,000","54,960,000.00",1.73\n'
           'HANG SENG IDX FUT 11/27/26,HIX6,Hong Kong,23984,895,"44,758,650.00",1.41\n'
           'CALL HSI WEEKLY OPTIONS 11/13/26 24800,,,1,"-2,674","-133,700.00",0.00\n')

    def test_parse_and_classify(self):
        from backend.data.globalx_adapter import parse_csv_text
        rows = parse_csv_text(self.CSV)
        self.assertEqual(len(rows), 4)
        self.assertEqual(rows[0]["ticker"], "700 HK")
        self.assertEqual(rows[0]["quantity"], 411640.0)
        r = compute_coverage({"as_of": "2026-11-12", "rows": rows}, index_level=24008.55)
        self.assertEqual(r["bucket_counts"], {"EQUITY": 1, "CASH": 1, "FUTURE_LONG": 1, "CALL_SHORT": 1})
        self.assertAlmostEqual(r["equity_mv"], 164162032.0, places=2)
        self.assertAlmostEqual(r["futures_notional"], 895 * 23984 * 50, places=2)
        self.assertAlmostEqual(r["cash_mv"], 54960000.0, places=2)
