import unittest

from crawler.collection import CollectionError, Document
from crawler.sources.public_learning import EzlearnCrawler, MhiCrawler


class LearningTests(unittest.TestCase):
    def test_course_page_uses_displayed_number_even_when_form_defaults_to_one(self):
        crawler = EzlearnCrawler(['台語'], 3, 10)
        html = """<main><span>頁2(共有3頁)</span><form id="courses_search">
        <input name="page" value="1"><input name="keyword" value="台語"></form>
        <div onclick="document.location.href='/courses/detail/123';"></div>
        <button aria-label="下一頁"></button></main>"""
        urls, more = crawler.listing(Document(html), crawler.search_url('台語', 2))
        self.assertEqual(urls, ['https://ezlearn.ntpc.gov.tw/courses/detail/123'])
        self.assertEqual(more, [crawler.search_url('台語', 3)])
        with self.assertRaises(CollectionError):
            crawler.listing(Document(html), crawler.search_url('台語', 3))

    def test_mhi_ignores_navigation_and_keeps_organizer_link(self):
        html = """<nav>臺北市</nav><div class="title detail"><h2>台語講座</h2></div>
        <div id="container"><h3>活動介紹</h3><p>活動地點：高雄市</p>
        <a href="https://example.org/event">報名</a></div>"""
        crawler = MhiCrawler(['台語'], 2, 5)
        self.assertEqual(crawler.detail(Document(html)), ('', ''))
        title, body = crawler.detail(Document(html.replace('高雄市', '新北市')))
        self.assertEqual(title, '台語講座')
        self.assertIn('https://example.org/event', body)
