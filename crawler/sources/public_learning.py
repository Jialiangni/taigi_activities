"""Public course and language activity listings. All matches require review."""
import re
from urllib.parse import parse_qs, urlencode, urlsplit

from ..collection import Collector, CollectionError, Document, Result, candidate, relevant


class PublicLearningCrawler(Collector):
    def collect(self, client):
        client = client.scoped([self.host])
        result = Result(self.source_id, 'official_learning_directory')
        queue = list(self.start_urls())
        seen, details = set(), {}
        while queue and len(seen) < self.pages:
            url = queue.pop(0)
            if url in seen:
                continue
            seen.add(url)
            try:
                html, ev = client.get(url)
                urls, more = self.listing(Document(html), ev['final_url'])
                details.update(dict.fromkeys(urls))
                queue.extend(more)
            except CollectionError as exc:
                result.error(url, exc)
        for url in list(details)[:self.details]:
            try:
                html, ev = client.get(url)
                if urlsplit(url).path != urlsplit(ev['final_url']).path:
                    raise CollectionError('unexpected_detail_redirect')
                title, body = self.detail(Document(html))
                if relevant(title + ' ' + body, self.keywords):
                    result.candidates.append(candidate(self.source_id, url, title, body, ev))
            except CollectionError as exc:
                result.error(url, exc)
        if queue or len(details) > self.details:
            result.notes.append('search_or_detail_limit_reached')
            if result.status == 'ok':
                result.status = 'partial'
        if result.errors and result.candidates:
            result.status = 'partial'
        return result

    def __init__(self, keywords, pages, details):
        self.keywords, self.pages, self.details = keywords, pages, details


class EzlearnCrawler(PublicLearningCrawler):
    host = 'ezlearn.ntpc.gov.tw'
    source_id = 'ntpc_ezlearn'

    def search_url(self, word, page):
        return 'https://' + self.host + '/courses?' + urlencode({'keyword': word, 'page': page, 'perPages': 12})

    def start_urls(self):
        return [self.search_url(word, 1) for word in self.keywords]

    def listing(self, doc, url):
        params = parse_qs(urlsplit(url).query)
        form = next((n for n in doc.root.all('form') if n.attrs.get('id') == 'courses_search'), None)
        fields = {n.attrs.get('name'): n.attrs.get('value') for n in form.all('input')} if form else {}
        if not fields.get('keyword') or [fields['keyword']] != params.get('keyword'):
            raise CollectionError('ezlearn_search_changed')
        links = []
        for node in doc.root.all('div'):
            match = re.fullmatch(r"document\.location\.href='(/courses/detail/[0-9]+)';", node.attrs.get('onclick', ''))
            if match:
                links.append('https://' + self.host + match[1])
        page_text = doc.content()
        current = re.search(r'頁\s*(\d+)\s*\(共有\s*\d+\s*頁\)', page_text)
        if links and (not current or [current[1]] != params.get('page')):
            raise CollectionError('ezlearn_page_changed')
        if not links and '共0筆課程' not in page_text:
            raise CollectionError('ezlearn_listing_changed')
        more = [self.search_url(fields['keyword'], int(params['page'][0]) + 1)
                for n in doc.root.all('button') if n.attrs.get('aria-label') == '下一頁' and 'disabled' not in n.attrs]
        return links, more

    def detail(self, doc):
        title = next((n.text() for n in doc.root.all('h2') if n.attrs.get('id') == 'page-title'), '')
        main = next(doc.root.all('main'), None)
        if not title or main is None or '課程名稱：' + title not in main.text():
            raise CollectionError('ezlearn_course_changed')
        return title, ' '.join(main.text().split())


class MhiCrawler(PublicLearningCrawler):
    host = 'mhi.moe.edu.tw'
    source_id = 'moe_mhi'

    def start_urls(self):
        return ['https://' + self.host + '/activity/index.html?lang=/003/']

    def listing(self, doc, url):
        links, more = [], []
        for target, _, node in doc.links(url):
            parts = urlsplit(target)
            if parts.hostname != self.host:
                continue
            if re.fullmatch(r'/activity/[a-f0-9-]{36}/', parts.path):
                links.append(target)
            elif parts.path == '/activity/index.html' and node.attrs.get('title') == '下一頁':
                more.append(target)
        if not links:
            raise CollectionError('mhi_listing_changed')
        return links, more

    def detail(self, doc):
        box = next((n for n in doc.root.all('div') if n.attrs.get('id') == 'container'), None)
        heading = next((n for n in doc.root.all('div') if {'title','detail'} <= set(n.attrs.get('class','').split())), None)
        section = next((n.text() for n in box.all('h3') if n.text() in ('活動介紹', '學習介紹')), None) if box else None
        if not heading or not section:
            raise CollectionError('mhi_announcement_changed')
        body = box.text().split(section, 1)[1]
        if not re.search(r'臺北|台北|新北|桃園', body):
            return '', ''
        references = [n.attrs['href'] for n in box.all('a') if n.attrs.get('href', '').startswith('https://')]
        return heading.text(), ' '.join(body.split()) + '\n' + '\n'.join(dict.fromkeys(references))
