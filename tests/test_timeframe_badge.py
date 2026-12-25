"""The chart's timeframe is unmistakable: a badge in every chart header, on the interactive chart and on the PNG."""
import json
import re
import shutil
import unittest

import test_app
from test_app import m
from test_patterns import RESIST, one, zigzag_df

PAT = ("{id: 7, pair: 'EEE/USDT:USDT', base: 'EEE', exchange: 'binance', tf: '1h', kind: 'flag', name: 'Bull flag', side: 'bullish',"
       " state: 'broke out', captured: WATCH.pattern.captured}")
# A page just real enough for drawLive(): the chart library answers anything, the box keeps the HTML it is given.
DRAW = """(function(){
  var any = new Proxy(function(){}, {get: function(t, k){ return k === Symbol.toPrimitive ? function(){ return 0; } : any; }, apply: function(){ return any; }});
  globalThis.LightweightCharts = any;
  globalThis.getComputedStyle = function(){ return {getPropertyValue: function(){ return ''; }}; };
  document.createElement = function(){ var t = {}; t.content = {querySelector: function(){
    return {dataset: {cap: 'x', tag: (/data-tag="([^"]*)"/.exec(t.innerHTML) || [, ''])[1].replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&quot;/g, '"').replace(/&amp;/g, '&')}}; }}; return t; };
  var part = {style: {}, setAttribute: function(){}, addEventListener: function(){}};
  var box = {classList: {contains: function(){ return false; }}, querySelector: function(){ return part; }};
  drawLive(box, {bars: [[0, 1, 2, 1, 2, 0.1, 0.2], [3600, 2, 3, 2, 3, 0.2, 0.1]], step: 3600, end: 1, from: 0, levels: [], leg: null, divs: [], pattern: null}, %s, true, true);
  return box.innerHTML;
})()"""


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class PageBadge(unittest.TestCase):
    js_value = test_app.PageLogic.js_value

    @classmethod
    def setUpClass(cls):
        test_app.PageLogic.setUpClass.__func__(cls)
        cls.html = m.app.test_client().get("/").get_data(as_text=True)

    def head(self, expr):
        return re.search(r'<div class="chead">(.*?)<div class="cbox', self.js_value(expr), re.S).group(1)

    def test_every_chart_header_names_the_coin_and_its_timeframe(self):
        for expr, coin, tf in (("chartBlock(YES, '4h')", "AAA", "4H"),
                               ("(_prows = [%s], watchDetail(WATCH))" % PAT, "EEE", "1H"),
                               ("ptDetail(%s)" % PAT, "EEE", "1H")):
            self.assertIn('<b>%s</b><span class="tfb">%s</span>' % (coin, tf), self.head(expr), expr)

    def test_labels_read_4H_1H_1D_15m(self):
        self.assertEqual(self.js_value("['4h', '1h', '1d', '15m'].map(tfLabel)"), ["4H", "1H", "1D", "15m"])

    def test_the_enlarged_chart_shows_the_timeframe_of_its_image(self):
        self.assertRegex(self.html, r'<div class="zhead">.*<span id="zoomTf" class="tfb"')      # a span: a <button> would close the dialog
        got = self.js_value("(document.querySelector = function(){ return null; }, els.zoom = {showModal: function(){}},"
                            " [chartSrc(YES, '4h', 'now', 1, false), ptSrc(%s, false), 'x.png'].map(function(s){ zoomChart(s, 'x');"
                            " return [els.zoomTf.textContent, els.zoomTf.hidden]; }))" % PAT)
        self.assertEqual(got, [["4H", False], ["1H", False], ["", True]])

    def test_the_interactive_chart_carries_an_overlay_label(self):
        got = self.js_value(DRAW % ("ptPng(%s, 'x')" % PAT))
        self.assertRegex(got, r'<div class="lwc" role="img"><div class="lwtag">EEE/USDT &middot; <span class="tfb">1H</span> &middot; BINANCE</div></div>')
        self.assertRegex(self.html, r"\.lwtag\{[^}]*pointer-events:none")

    def test_a_divergence_hands_its_own_label_to_the_chart(self):
        png = self.js_value("(function(){ var got; liveChart = function(box, src, png){ got = png; }; nowSay = function(){ return ''; };"
                            " els.chBox = {classList: {contains: function(){ return false; }}};"
                            " showChart(YES, '4h', {as_of_ms: 1, last: 10}); return got; })()")
        self.assertIn('AAA/USDT &middot; <span class="tfb">4H</span> &middot; BINANCE', self.js_value(DRAW % json.dumps(png)))


class PngBadge(unittest.TestCase):
    def check(self, fig, label):
        from matplotlib.backends.backend_agg import FigureCanvasAgg
        FigureCanvasAgg(fig)
        fig.canvas.draw()
        r = fig.canvas.get_renderer()
        pill = [t for t in fig.artists if t.get_text() == label]
        self.assertEqual(len(pill), 1)
        self.assertEqual(pill[0].get_fontweight(), "bold")
        self.assertGreater(pill[0].get_fontsize(), 11)                   # larger than the title beside it
        box = pill[0].get_bbox_patch().get_window_extent(r)
        self.assertLessEqual(box.y1, fig.bbox.y1)
        title = fig._suptitle if fig._suptitle else fig.axes[0].title
        words = title.get_window_extent(r)
        line = words.height / len(title.get_text().split("\n"))
        self.assertGreaterEqual(box.y0, words.y1 - line - 1)              # inside the title's empty first line

    def test_both_kinds_of_chart_wide_and_narrow(self):
        test_app.Chart.setUp(self)                                       # the fixture signal, as self.hit
        df = zigzag_df(RESIST)
        for narrow in (False, True):
            self.check(m.pattern_figure(df, one(df, "resistance"), "TEST", "4h", narrow), "4H")
            self.check(m.chart_figure(*self.hit, narrow=narrow), "1H")


if __name__ == "__main__":
    unittest.main()
