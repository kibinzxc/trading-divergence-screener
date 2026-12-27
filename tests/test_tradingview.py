"""The TradingView controls (TradingView, Copy, Charted) on every coin row and in the chart headers."""
import json
import re
import shutil
import unittest

import test_app
from test_app import m

# Just enough DOM for the handlers: one row's controls, a store, and what window.open / the clipboard received.
DOM = """
(function(){
  globalThis.store = {};
  globalThis.localStorage = new Proxy({getItem: function(k){ return k in store ? store[k] : null; },
    setItem: function(k, v){ store[k] = String(v); }, removeItem: function(k){ delete store[k]; }},
    {ownKeys: function(){ return Object.keys(store); }, getOwnPropertyDescriptor: function(){ return {enumerable: true, configurable: true}; }});
  globalThis.opened = []; globalThis.window = {open: function(){ opened.push([].slice.call(arguments)); }};
  globalThis.setTimeout = function(){};
  globalThis.clip = function(c){ Object.defineProperty(globalThis, 'navigator', {value: {clipboard: c}, configurable: true}); };
  globalThis.btn = function(sym){ var box = {dataset: {tv: sym}, appendChild: function(t){ box.area = t; }};
    return {textContent: 'Copy', parentNode: box, closest: function(){ return box; }, focus: function(){}}; };
  globalThis.at = function(iso){ Date.now = function(){ return Date.parse(iso); }; };
})(),
"""


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class TradingViewControls(unittest.TestCase):
    js_value = test_app.PageLogic.js_value

    @classmethod
    def setUpClass(cls):
        test_app.PageLogic.setUpClass.__func__(cls)
        cls.html = m.app.test_client().get("/").get_data(as_text=True)

    def run_dom(self, expr, tz=None):
        return self.js_value("(" + DOM + expr + ")", tz)

    def controls(self, html, sym):
        """Every set of controls in `html` is for `sym` and complete; how many there are."""
        got = re.findall(r'<span class="tvc" data-tv="([^"]+)" onclick="tvHold\(event\)">(.*?)</span>', html)
        for s, inner in got:
            self.assertEqual(s, sym)
            for call in ("tvOpen(this)", "tvCopy(this)", "tvTick(this)"):
                self.assertIn('onclick="%s"' % call, inner)
        return len(got)

    def test_every_symbol_format_on_every_exchange(self):
        cases = {"BTC/USDT:USDT": "BTC", "BTC/USDT": "BTC", "BTC-USDT-SWAP": "BTC", "BTCUSDT": "BTC", "BTC": "BTC", "btc/usdt:usdt": "BTC",
                 "1000PEPEUSDT": "1000PEPE", "1000PEPE/USDT:USDT": "1000PEPE", "SHIB1000/USDT:USDT": "SHIB1000", "币安人生/USDT:USDT": "币安人生"}
        for ex in ("binance", "okx", "bybit"):
            got = self.js_value("%s.map(function(s){ return tvSymbol('%s', s); })" % (json.dumps(list(cases)), ex))
            self.assertEqual(got, ["%s:%sUSDT.P" % (ex.upper(), b) for b in cases.values()])

    def test_a_row_without_an_exchange_takes_the_scans(self):
        ctl = lambda expr: re.search('data-tv="([^"]+)"', self.js_value(expr)).group(1)
        self.assertEqual(ctl("(scanMeta = {exchange: 'okx'}, buildRow(YES))"), "OKX:AAAUSDT.P")
        self.assertEqual(ctl("(scanMeta = {exchange: 'all'}, buildRow(YES))"), "BINANCE:AAAUSDT.P")      # All reads Binance first
        self.assertEqual(ctl("(scanMeta = {exchange: 'okx'}, buildRow(Object.assign({}, YES, {exchange: 'bybit'})))"), "BYBIT:AAAUSDT.P")

    def test_controls_on_scan_and_watch_rows_and_their_charts(self):
        self.assertEqual(self.controls(self.js_value("buildRow(YES)"), "BINANCE:AAAUSDT.P"), 1)
        self.assertEqual(self.controls(self.js_value("buildRow(WATCH)"), "BINANCE:EEEUSDT.P"), 1)
        self.assertEqual(self.controls(self.js_value("chartBlock(YES, '4h')").split('class="cbox')[0], "BINANCE:AAAUSDT.P"), 1)
        watch = self.js_value("(_prows = [{id: 7, pair: 'EEE/USDT:USDT', exchange: 'binance', tf: '1h', kind: 'flag', side: 'bullish',"
                              " state: 'broke out', captured: WATCH.pattern.captured}], watchDetail(WATCH))")
        self.assertEqual(self.controls(watch.split('class="cbox')[0], "BINANCE:EEEUSDT.P"), 1)

    def test_controls_on_pattern_rows_and_their_chart(self):
        p = "{id: 1, pair: 'BTC/USDT:USDT', exchange: 'bybit', tf: '4h', kind: 'flag', side: 'bullish', name: 'Bull flag', state: 'forming', n_touches: 3, captured: 1}"
        self.assertEqual(self.controls(self.js_value("ptRow(%s)" % p), "BYBIT:BTCUSDT.P"), 1)
        self.assertEqual(self.controls(self.js_value("ptDetail(%s)" % p).split('class="cbox')[0], "BYBIT:BTCUSDT.P"), 1)

    def test_controls_on_early_rows(self):
        r = ("{pair: 'SKY/USDT:USDT', base: 'SKY', exchange: 'okx', score: 60, groups: {squeeze: 1, base: 1, setup: 1}, setups: [], unchecked: [],"
             " base_facts: {bb_pct: 5}}")
        self.assertEqual(self.controls(self.js_value("erRow(%s)" % r), "OKX:SKYUSDT.P"), 1)

    def test_controls_on_mover_rows_use_the_exchange_that_was_scanned(self):
        # mover rows carry no exchange; the select may have been changed since the scan
        html = self.js_value("(mvExch = 'bybit', els.mvExchange = {value: 'okx'},"
                             " mvRow({pair: '1000PEPE/USDT:USDT', base: '1000PEPE', score: 50}, 0, false).innerHTML)")
        self.assertEqual(self.controls(html, "BYBIT:1000PEPEUSDT.P"), 1)

    def test_the_enlarged_chart_takes_the_open_charts_controls(self):
        self.assertRegex(self.html, r'<div class="zhead">.*id="zoomTv"')
        got = self.js_value("(document.querySelector = function(s){ return s === '#pg-scan .chartbig .tvc' ? {outerHTML: 'CTL'} : null; },"
                            " els.zoom = {showModal: function(){}}, zoomChart('x.png', 'BTC'), els.zoomTv.innerHTML)")
        self.assertEqual(got, "CTL")

    def test_the_controls_leave_the_enlarged_chart_open(self):
        # a click bubbles from its target up to the dialog, through the page's own inline handlers
        dialog = re.search(r'<dialog id="zoom"[^\n]*? onclick="([^"]*)">', self.html).group(1)
        group = re.search(r'<span class="tvc"[^>]* onclick="([^"]*)"', self.js_value("tvCtl(YES)")).group(1)
        got = self.js_value("""(function(){
          var closed = function(path, inHead){      /* path: [tag, onclick] from the target up to the dialog */
            var n = 0, stop = false, dlg = {close: function(){ n++; }};
            var e = {target: {tagName: path[0][0], closest: function(){ return inHead ? {} : null; }}, stopPropagation: function(){ stop = true; }};
            path.concat([['DIALOG', %s]]).forEach(function(p){
              if(!stop && p[1]) new Function('event', 'tvHold', p[1]).call(dlg, e, tvHold); });
            return n; };
          var g = ['SPAN', %s], head = ['DIV', ''];
          return [closed([['BUTTON', ''], g, head], true), closed([['I', ''], ['BUTTON', ''], g, head], true), closed([['TEXTAREA', ''], g, head], true),
                  closed([['BUTTON', ''], head], true), closed([['IMG', '']], false), closed([['DIALOG', '']], false)];
        })()""" % (json.dumps(dialog), json.dumps(group)))
        self.assertEqual(got, [0, 0, 0, 1, 1, 1])      # TradingView/Copy/Charted, inside one, the copy textarea; Close, the image, the backdrop

    def test_each_tab_has_a_count_and_a_reset(self):
        for page, tbody in (("scan", "resB"), ("early", "erB"), ("movers", "mvB"), ("patterns", "ptB")):
            part = self.html.split('<div id="pg-%s"' % page)[1].split('<div id="pg-')[0]
            self.assertRegex(part, r'<span class="cht" data-tb="%s" hidden onclick="tvHold\(event\)">Charted '
                                   r'<b class="num"></b> <button[^>]* onclick="tvReset\(this\)"' % tbody)

    def test_a_click_on_the_controls_goes_no_further(self):
        self.assertEqual(self.js_value("(function(){ var n = 0; tvHold({stopPropagation: function(){ n++; }}); return n; })()"), 1)

    def test_tv_opens_the_named_tab(self):
        self.assertEqual(self.run_dom("tvOpen(btn('BINANCE:1000PEPEUSDT.P')), opened"),
                         [["https://www.tradingview.com/chart/?symbol=BINANCE%3A1000PEPEUSDT.P", "screener_tv"]])

    def test_ticks_are_kept_under_the_philippine_date_and_reset_the_next_day(self):
        expr = ("at('2026-12-25T15:59:00Z'), store.mvThin = '1', tvTick(btn('OKX:BTCUSDT.P')), [Object.assign({}, store), tvTicked(),"
                " at('2026-12-25T16:00:00Z'), tvTicked(), tvTick(btn('OKX:ETHUSDT.P')), Object.assign({}, store)]")
        for tz in ("America/Los_Angeles", "Pacific/Kiritimati"):
            first, on, _, next_day, _, second = self.run_dom(expr, tz)
            self.assertEqual(first, {"mvThin": "1", "charted:2026-12-25": '["OKX:BTCUSDT.P"]'})
            self.assertEqual((on, next_day), (["OKX:BTCUSDT.P"], []))
            self.assertEqual(second, {"mvThin": "1", "charted:2026-12-26": '["OKX:ETHUSDT.P"]'})      # yesterday's is dropped

    def test_a_second_tick_unticks_and_a_broken_store_reads_as_empty(self):
        self.assertEqual(self.run_dom("tvTick(btn('A')), tvTick(btn('B')), tvTick(btn('A')), tvTicked()"), ["B"])
        self.assertEqual(self.run_dom("at('2026-12-25T00:00:00Z'), ['{', 'null', '{}'].map(function(v){ store['charted:2026-12-25'] = v; return tvTicked(); })"),
                         [[], [], []])

    def test_count_dim_and_reset_cover_the_listed_coins_once_each(self):
        # two rows of one coin and one of another are listed; C is ticked on some other tab
        got = self.run_dom("""(function(){
          var rows = ['A', 'A', 'B'].map(function(s){ var el = {dataset: {tv: s}, tr: {}, tick: {}};
            el.closest = function(){ return {classList: {toggle: function(k, on){ el.tr[k] = on; }}}; };
            el.querySelector = function(){ return {setAttribute: function(k, v){ el.tick[k] = v; }}; }; return el; });
          var n = {}, c = {dataset: {tb: 'resB'}, querySelector: function(){ return n; }};
          document.querySelectorAll = function(s){ return s === '.tvc' || s === '#resB .tvc' ? rows : s === '.cht' ? [c] : []; };
          ['A', 'C'].forEach(function(s){ tvTick(btn(s)); });
          var out = [n.textContent, c.hidden, rows.map(function(r){ return [r.tr.charted, r.tick['aria-pressed']]; })];
          tvReset({closest: function(){ return c; }});
          return out.concat([n.textContent, tvTicked()]);
        })()""")
        self.assertEqual(got, ["1/2", False, [[True, True], [True, True], [False, False]], "0/2", ["C"]])

    def test_every_list_repaints_its_ticks(self):
        for draw in ("renderAll([YES])", "renderEarly({})", "renderMovers()", "renderPatterns()"):
            self.assertGreater(self.js_value("(function(){ var n = 0; tvPaint = function(){ n++; }; %s; return n; })()" % draw), 0, draw)

    def test_copy_uses_the_clipboard_and_says_so(self):
        got = self.run_dom("clip({writeText: function(t){ clip.got = t; return Promise.resolve(); }}), (function(){ var b = btn('OKX:BTCUSDT.P');"
                           " return Promise.resolve(tvCopy(b)).then(function(){ return [clip.got, b.textContent]; }); })()")
        self.assertEqual(got, ["OKX:BTCUSDT.P", "Copied"])

    def test_copy_falls_back_without_a_clipboard_or_when_it_refuses(self):
        for c in ("undefined", "{writeText: function(){ return Promise.reject(new Error('denied')); }}"):
            for ok, word in (("true", "Copied"), ("false", "Failed")):
                got = self.run_dom("""clip(%s), (function(){ var b = btn('OKX:BTCUSDT.P'), log = [];
                  document.createElement = function(t){ return {style: {}, setAttribute: function(){}, select: function(){ log.push(t + ' ' + this.value); },
                    remove: function(){ log.push('removed'); }}; };
                  document.execCommand = function(k){ log.push(k); return %s; };
                  return Promise.resolve(tvCopy(b)).then(function(){ return [log, b.textContent]; }); })()""" % (c, ok))
                self.assertEqual(got, [["textarea OKX:BTCUSDT.P", "copy", "removed"], word])

    # ── Export to TradingView: the listed scan coins as one watchlist file ──

    # What a click needs: the listed coins, the download link, the Blob it points at, the hint.
    EXPORT = """(function(){
      globalThis.dl = []; globalThis.blobs = []; globalThis.log = [];
      globalThis.Blob = function(parts, o){ this.text = parts.join(''); this.type = o.type; };
      globalThis.URL = {createObjectURL: function(b){ blobs.push(b); return 'blob:x'; }, revokeObjectURL: function(){}};
      globalThis.listed = function(syms){ document.querySelectorAll = function(s){
        return s === '#resB .tvc' ? syms.map(function(t){ return {dataset: {tv: t}}; }) : []; }; };
      document.createElement = function(t){ return t === 'a' ? {click: function(){ dl.push(this.download); }}
        : {style: {}, setAttribute: function(){}, select: function(){ log.push(t + ' ' + this.value); }, remove: function(){}}; };
      document.execCommand = function(){ return true; };
      globalThis.xbtn = {parentNode: {appendChild: function(){}}, focus: function(){}};
      globalThis.hint = function(){ return document.getElementById('tvExpHint').textContent; };
    })(),"""

    def test_the_watchlist_is_comma_separated_once_each_in_display_order(self):
        got = self.js_value("tvWatchlist([['binance', 'ZEC/USDT:USDT'], ['okx', 'BTC-USDT-SWAP'], ['bybit', '1000PEPEUSDT'], ['all', 'AAA'],"
                            " ['binance', 'ZECUSDT'], ['okx', 'BTC/USDT:USDT']].map(function(p){ return tvSymbol(p[0], p[1]); }))")
        self.assertEqual(got, "BINANCE:ZECUSDT.P,OKX:BTCUSDT.P,BYBIT:1000PEPEUSDT.P,BINANCE:AAAUSDT.P")
        self.assertEqual(self.js_value("tvWatchlist([])"), "")

    def test_the_file_is_named_for_the_philippine_date(self):
        for tz in ("America/Los_Angeles", "Pacific/Kiritimati"):
            self.assertEqual(self.run_dom("at('2026-12-25T15:59:00Z'), [tvFile(), (at('2026-12-25T16:00:00Z'), tvFile())]", tz),
                             ["tradingview-watchlist-2026-12-25.txt", "tradingview-watchlist-2026-12-26.txt"])

    def test_the_export_button_sits_in_the_results_bar_disabled_until_coins_are_listed(self):
        bar = self.html.split('<div id="resWrap"')[1].split('<div class="tw">')[0]
        self.assertRegex(bar, r'<button type="button" class="gbtn" id="tvExp" onclick="tvExport\(this\)" disabled [^>]*>Export to TradingView \(0\)</button>'
                              r'<span id="tvExpHint" role="status"></span>')
        self.assertEqual(self.html.count('id="tvExp"'), 1)

    def test_the_button_counts_the_listed_coins_once_each(self):
        got = self.run_dom(self.EXPORT + "[['A', 'A', 'B'], []].map(function(s){ listed(s); tvPaint();"
                           " var b = document.getElementById('tvExp'); return [b.textContent, b.disabled]; })")
        self.assertEqual(got, [["Export to TradingView (2)", False], ["Export to TradingView (0)", True]])

    def test_the_count_follows_the_filter_and_the_fold(self):
        # the table holds only the rows the filter and the fold leave, so the listed coins are the ones on show
        html = lambda setup: self.js_value("(%s, renderAll([YES, WATCH, Object.assign({}, YES, {pair: 'EEE/USDT:USDT', base: 'EEE'})]),"
                                           " document.getElementById('resB').innerHTML)" % setup)
        syms = lambda setup: list(dict.fromkeys(re.findall('data-tv="([^"]+)"', html(setup))))
        self.assertEqual(sorted(syms("af = 'all'")), ["BINANCE:AAAUSDT.P", "BINANCE:EEEUSDT.P"])      # EEE is on two rows
        self.assertEqual(syms("af = 'pat'"), ["BINANCE:EEEUSDT.P"])

    def test_all_4h_exports_its_no_rows_until_they_are_folded(self):
        # YES and NO diverge on 4H, WATCH and the 1H row do not: the export lists what All 4H leaves on the table
        syms = lambda setup: sorted(set(re.findall('data-tv="([^"]+)"', self.js_value(
            "(hasScanned = false, setF({dataset: {f: 'any4h'}}), %s renderAll([YES, NO, WATCH, row1h('HHH', 'enter', 'x')]),"
            " document.getElementById('resB').innerHTML)" % setup))))
        self.assertEqual(syms(""), ["BINANCE:AAAUSDT.P", "BINANCE:DDDUSDT.P"])
        self.assertEqual(syms("showNo = false,"), ["BINANCE:AAAUSDT.P"])

    def test_export_downloads_copies_and_says_so(self):
        got = self.run_dom(self.EXPORT + "at('2026-12-25T00:00:00Z'), listed(['OKX:BTCUSDT.P', 'BYBIT:ETHUSDT.P', 'OKX:BTCUSDT.P']),"
                           " clip({writeText: function(t){ clip.got = t; return Promise.resolve(); }}),"
                           " Promise.resolve(tvExport(xbtn)).then(function(){ return [dl, blobs[0].text, blobs[0].type, clip.got, hint()]; })")
        self.assertEqual(got, [["tradingview-watchlist-2026-12-25.txt"], "OKX:BTCUSDT.P,BYBIT:ETHUSDT.P", "text/plain", "OKX:BTCUSDT.P,BYBIT:ETHUSDT.P",
                               "Downloaded 2 symbols (.txt) and copied \u2013 in TradingView: Watchlist \u2192 Import list"])

    def test_export_still_downloads_when_the_copy_fails(self):
        plain = "Downloaded 1 symbol (.txt) \u2013 in TradingView: Watchlist \u2192 Import list"
        for c, cmd in (("undefined", "return false;"), ("undefined", "throw new Error('no');"),
                       ("{writeText: function(){ return Promise.reject(new Error('denied')); }}", "return false;")):
            got = self.run_dom(self.EXPORT + "listed(['OKX:BTCUSDT.P']), clip(%s), document.execCommand = function(){ %s },"
                               " Promise.resolve(tvExport(xbtn)).then(function(){ return [dl.length, hint()]; })" % (c, cmd))
            self.assertEqual(got, [1, plain])
        # plain HTTP on the LAN: no navigator.clipboard, the textarea copy works
        got = self.run_dom(self.EXPORT + "listed(['OKX:BTCUSDT.P']), clip(undefined), tvExport(xbtn), [log, hint()]")
        self.assertEqual(got, [["textarea OKX:BTCUSDT.P"], plain.replace(" (.txt)", " (.txt) and copied")])

    def test_export_does_nothing_with_no_coins_listed(self):
        self.assertEqual(self.run_dom(self.EXPORT + "listed([]), tvExport(xbtn), [dl, blobs.length, hint() || '']"), [[], 0, ""])


if __name__ == "__main__":
    unittest.main()
