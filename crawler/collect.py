"""Collect review candidates from real sources; never write the published calendar."""
import argparse
import json
import os
import time
from collections import Counter
from .diagnostics import error_location
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from .collection import Client, CollectionError, Result, KEYWORDS, TAIPEI
from .culture import CultureCrawler
from .institutions import registry
from .web_sources import WebsiteCrawler
from .library_sources import LibraryListingCrawler
from .sources.public_learning import EzlearnCrawler, MhiCrawler
from .sources.accupass import AccupassCrawler
from .sources.opentix import OpentixCrawler
from .sources.eraticket import EraTicketCrawler
from .sources.instagram import InstagramCrawler
from .sources.li_kang_khiok import LiKangKhiokCrawler
from .sources.le_chang import LeChangCrawler
from .sources.tmofa import TmofaCrawler
from .sources.tfam import TfamCrawler
from .sources.gameislearning import GameIsLearningCrawler


def collectors(config, selected=None):
    keywords = config.get('keywords') or KEYWORDS
    limits = config.get('limits', {})
    pages, details = limits.get('search_pages', 20), limits.get('details', 200)
    definitions = registry()
    sources = {
        'ntpc_ezlearn': EzlearnCrawler(keywords, pages, details),
        'moe_mhi': MhiCrawler(keywords, pages, details),
        'accupass': AccupassCrawler(keywords, pages, details),
        'opentix': OpentixCrawler(keywords, pages, details),
        'eraticket': EraTicketCrawler(keywords, pages, details),
        'culture_open_data': CultureCrawler(keywords, definitions),
        'instagram': InstagramCrawler(hashtags=config.get('instagram_hashtags'), keywords=keywords, max_pages=pages),
        'li_kang_khiok': LiKangKhiokCrawler(keywords, limits.get('feed_pages', 5),
                                             max_details=limits.get('foundation_details', 30)),
        'le_chang': LeChangCrawler(keywords, limits.get('feed_pages', 5)),
        'gameislearning': GameIsLearningCrawler(pages, details),
    }
    for spec in definitions:
        cls = LibraryListingCrawler if spec.get('collector') == 'library_listing' else WebsiteCrawler
        sources[spec['id']] = cls(spec, keywords, limits.get('website_pages', 30))
    sources['tmofa'] = TmofaCrawler(keywords)
    sources['tfam'] = TfamCrawler(keywords)
    requested = set(selected or sources)
    for group in ('public_libraries', 'museums', 'government', 'organizations', 'community_centers'):
        if group in requested:
            requested.remove(group)
            requested.update(s['id'] for s in definitions if s['group'] == group)
    unknown = requested - set(sources)
    if unknown:
        raise ValueError('Unknown sources: ' + ', '.join(sorted(unknown)))
    return {k: v for k, v in sources.items() if k in requested}


def run(config, output, selected=None, client_factory=Client):
    instances = collectors(config, selected)
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    results = []
    def work(pair):
        key, instance = pair
        started_at = datetime.now(TAIPEI).isoformat(timespec='seconds')
        started = time.monotonic()
        print('{}: collection started'.format(key), flush=True)
        client = client_factory()
        client.progress = lambda count: print('{}: {} successful responses'.format(key, count), flush=True)
        client.diagnostic = lambda record: print('{}: request_error {}'.format(
            key, json.dumps(record, ensure_ascii=True)), flush=True)
        try:
            result = instance.collect(client)
        except CollectionError as e:
            result = Result(key, 'collector')
            result.error(key, e)
        except Exception as e:
            # Preserve a failing source report while letting other independent sources finish.
            # Do not serialize exception values which may contain credentials.
            result = Result(key, 'collector', status='failed')
            result.errors.append({'code': 'unexpected_' + type(e).__name__,
                                  'location': error_location(e)})
        rows = {r['id']: r for r in result.candidates}
        result.candidates = list(rows.values())
        if result.errors and result.candidates:
            result.status = 'partial'
        data = result.to_dict()
        data['requests'] = client.requests
        data['request_failures'] = getattr(client, 'request_failures', [])
        data['duration_seconds'] = round(time.monotonic() - started, 3)
        data['started_at'] = started_at
        data['completed_at'] = datetime.now(TAIPEI).isoformat(timespec='seconds')
        return data
    workers = min(4, max(1, config.get('workers', 3)))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(work, item) for item in instances.items()]
        for future in as_completed(futures):
            data = future.result()
            target = output / (data['source_id'] + '.json')
            tmp = target.with_suffix('.tmp')
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
            tmp.replace(target)
            results.append(data)
            for error in data['errors']:
                print('{}: source_error {}'.format(data['source_id'], json.dumps(error, ensure_ascii=True)), flush=True)
            print('{}: {} / {} candidates'.format(data['source_id'], data['status'], len(data['candidates'])), flush=True)
    results.sort(key=lambda r: r['source_id'])
    report = {'schema_version': 1, 'collected_at': datetime.now(TAIPEI).isoformat(timespec='seconds'),
              'publication_changed': False, 'config': config,
              'sources': [dict({k: r[k] for k in ('source_id', 'method', 'status', 'errors', 'notes', 'coverage_complete')},
                              candidate_count=len(r['candidates']), successful_response_count=len(r['requests']),
                              started_at=r['started_at'], completed_at=r['completed_at'],
                              duration_seconds=r['duration_seconds'],
                              failed_attempt_count=len(r['request_failures'])) for r in results]}
    for summary, result in zip(report['sources'], results):
        if 'account_status' in result:
            summary['account_status'] = result['account_status']
        if 'page_status' in result:
            summary['page_status'] = result['page_status']
        if 'review_queue' in result:
            summary['review_item_count'] = len(result['review_queue'])
    # No tokens are accepted in config; only documented collection limits, keywords and tags.
    (output / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, default=Path('config.example.json'))
    parser.add_argument('--sources', help='Comma-separated source IDs or institution groups; default all')
    parser.add_argument('--output', type=Path, default=Path('data/candidates'))
    parser.add_argument('--max-details', type=int)
    parser.add_argument('--website-pages', type=int)
    args = parser.parse_args()
    config = json.loads(args.config.read_text(encoding='utf-8'))
    allowed = {'schema_version', 'keywords', 'limits', 'workers', 'instagram_hashtags'}
    if set(config) - allowed:
        parser.error('Unsupported configuration fields; do not place tokens in config')
    if args.max_details is not None:
        config.setdefault('limits', {})['details'] = args.max_details
    if args.website_pages is not None:
        config.setdefault('limits', {})['website_pages'] = args.website_pages
    for v in config.get('limits', {}).values():
        if not isinstance(v, int) or v < 1:
            parser.error('All collection limits must be positive integers')
    report = run(config, args.output, args.sources.split(',') if args.sources else None)
    summary_path = os.environ.get('GITHUB_STEP_SUMMARY')
    if summary_path:
        counts = Counter(r['status'] for r in report['sources'])
        lines = ['\n### 活動收集實際結果', '',
                 '來源狀態：' + ', '.join('{}={}'.format(k, v) for k, v in sorted(counts.items())),
                 '', '以下為收集結果，候選數不等於新增刊登活動數。詳細錯誤與程式位置見 event-review-candidates 附件的 report.json 及各來源 JSON。',
                 '', '| 來源 | 狀態 | 候選 | 失敗請求次數（含重試） | 耗時秒 | 錯誤代碼 |',
                 '| --- | --- | ---: | ---: | ---: | --- |']
        for row in report['sources']:
            codes = ', '.join(sorted({e['code'] for e in row['errors']})) or '—'
            lines.append('| {} | {} | {} | {} | {} | {} |'.format(
                row['source_id'], row['status'], row['candidate_count'],
                row['failed_attempt_count'], row['duration_seconds'], codes))
        with open(summary_path, 'a', encoding='utf-8') as handle:
            handle.write('\n'.join(lines) + '\n')
    # Missing optional social authorization is reported, not silently called successful.
    return 1 if any(r['status'] == 'failed' or r['errors'] for r in report['sources']) else 0


if __name__ == '__main__':
    raise SystemExit(main())
