"""Import a public CTFlearn statement. No arbitrary hosts, credentials or redirects."""
import re
from html.parser import HTMLParser
from urllib.request import HTTPRedirectHandler, Request, build_opener

URL = re.compile(r"""(?:[a-z][a-z0-9+.-]{0,24}://[^\s<>"'，。；、）】]+|\bnc[ \t]+[\w.:\[\]-]+[ \t]+\d{1,5}\b|(?:\b(?:[\w-]+\.)+[\w-]+|\blocalhost|\[[\da-f:]+\]):\d{1,5}\b(?:/[^\s<>"'，。；、）】]*)?)""",re.I)
PUBLIC = re.compile(r"https?://(?:www\.)?ctflearn\.com/challenge/([1-9][0-9]{0,7})/?",re.I)

def redact_links(text):
    text = re.sub(r'(?im)^\s*["\x27]?[a-z]:[\\/][^\r\n]*', '[本地路径]', text)
    text = re.sub(r'\[[^\]\r\n]*\]\((https?://[^\s)]+)\)', '[链接]', text, flags=re.I)
    return URL.sub('[链接]', text)


def remember_links(state, text):
    values=state.get('environment_links')
    if not isinstance(values, list):
        values=[]
    for match in URL.finditer(text):
        url=match.group().split("](")[0].rstrip(")]")
        if len(values)>=16:
            break
        if not PUBLIC.fullmatch(url) and url not in values and len(url)<=4096:
            values.append(url)
    if values:
        state['environment_links']=values


class Statement(HTMLParser):
    def __init__(self):
        super().__init__()
        self.depth = 0
        self.skip = 0
        self.complete = False
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if not self.depth:
            if not self.complete and tag == 'div' and dict(attrs).get('id') == 'description-display':
                self.depth = 1
            return
        if tag in ('script','style','template','noscript'):
            self.skip += 1
        if self.skip:
            return
        if tag == 'div':
            self.depth += 1
        if tag in ('br','p','li','div'):
            self.parts.append('\n')

    def handle_endtag(self, tag):
        if not self.depth:
            return
        if self.skip:
            if tag in ('script','style','template','noscript'):
                self.skip -= 1
        elif tag == 'div':
            self.depth -= 1
            self.complete = self.depth == 0

    def handle_data(self, data):
        if self.depth and not self.skip:
            self.parts.append(data)

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None

def read_public(number):
    if not re.fullmatch('[1-9][0-9]{0,7}',number):
        raise ValueError('编号无效')
    request = Request('https://ctflearn.com/challenge/'+number,
                      headers={'User-Agent':'Cairn/1.0.0 (public problem reader)'})
    try:
        with build_opener(NoRedirect()).open(request,timeout=16) as response:
            if response.status != 200 or response.headers.get_content_type() != 'text/html':
                raise ValueError()
            raw = response.read(1024*1024+1)
            if len(raw)>1024*1024:
                raise ValueError()
        parser = Statement()
        parser.feed(raw.decode("utf-8"))
        text = ''.join(parser.parts).strip()
        if not parser.complete or not text or len(text)>8000:
            raise ValueError()
        return text
    except (OSError,ValueError) as exc:
        raise ValueError('未能读取公开任务描述，请粘贴原始内容或添加本地附件。') from exc

def prepare(text, state, checkpoint, attached):
    remember_links(state,text)
    links = URL.findall(text)
    if not links:
        return text
    public = next((m for url in links if (m:=PUBLIC.fullmatch(url))), None)
    # User-supplied links stay in the local statement. Never send private paths to the model.
    clean = URL.sub('',text).strip()
    if public:
        checkpoint('读取公开任务描述')
        try:
            body = read_public(public[1])
        except ValueError:
            if not clean and not attached:
                raise
            state['source_notice']='公开任务描述读取失败，仅使用已粘贴的内容。'
        else:
            remember_links(state,body)
            state['public_statement'] = redact_links(body)
            clean = ('CTFlearn '+public[1]+'\n'+URL.sub('',body)+'\n'+clean).strip()
            if len(clean)>8000:
                raise ValueError('任务描述和要求合计超过 8000 字，请精简后重试。')
            checkpoint('已读取公开任务描述')
    else:
        if attached or clean:
            state['source_notice']='链接已记录，仅处理本地内容。'
    if not attached and not clean:
        raise ValueError('已记录网址。请提供任务描述正文、截图或本地附件，当前不会访问该站点。')
    return clean or '请分析本地附件'
