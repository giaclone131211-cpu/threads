from core.models import Comment, SearchHit


def c(username: str, text: str, likes: int) -> Comment:
    return Comment(username=username, text=text, likes=likes, replies=0,
                   posted_at=None, avatar_url=None, image_urls=[])


def hit(likes: int, replies: int) -> SearchHit:
    return SearchHit(url='https://www.threads.com/@x/post/1', username='x', excerpt='',
                     likes=likes, replies=replies, has_image=False, posted_at=None)


def make_post_html(replies=None, *, text='Bài thử', likes=100, reply_count=None,
                   code='ABC123', username='cohen.space', image_urls=None) -> str:
    """Trang bài dựng theo đúng hình dạng JSON nhúng của Threads thật (xem tests/fixtures/real_post.html)."""
    import json
    pk = '1111'
    edges = []
    for i, r in enumerate(replies or []):
        edges.append({'node': {'posts': {'edges': [{'node': {
            'code': f'R{i}', 'pk': f'2{i}', 'user': {'username': r['username'], 'profile_pic_url': None},
            'caption': None if r.get('text') is None else {'text': r['text']},
            'like_count': r.get('likes'), 'taken_at': 1794269221,
            'image_versions2': {'candidates': ([{'url': r['image_urls'][0]}] if r.get('image_urls') else [])},
            'carousel_media': [{'image_versions2': {'candidates': [{'url': url}]}}
                              for url in (r.get('image_urls') or [])],
            'text_post_app_info': {'direct_reply_count': 0, 'reply_to_post_id': r.get('to', pk), 'reply_level': 1},
        }}]}}})
    media = {
        'code': code, 'pk': pk, 'id': f'{pk}_9', 'user': {'username': username, 'profile_pic_url': 'https://img.example/a.jpg'},
        'caption': {'text': text}, 'like_count': likes, 'taken_at': 1794267070,
        'image_versions2': {'candidates': ([{'url': image_urls[0]}] if image_urls else [])},
        'carousel_media': [{'image_versions2': {'candidates': [{'url': url}]}}
                          for url in (image_urls or [])],
        'text_post_app_info': {'direct_reply_count': reply_count if reply_count is not None else len(edges),
                               'direct_replies': {'edges': edges, 'page_info': {'has_next_page': False}}},
    }
    data = {'require': [[None, None, None, [{'__bbox': {'result': {'data': {'media': media}}}}]]]}
    return (f'<html><head><link rel="canonical" href="https://www.threads.com/@{username}/post/{code}"></head><body>'
            f'<script type="application/json" data-sjs>{json.dumps(data, ensure_ascii=False)}</script></body></html>')
