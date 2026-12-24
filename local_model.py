"""TranslateGemma support for the loopback reader."""
import re
from urllib.parse import urlparse

MODEL = 'translategemma:12b'
TEMPLATE = """You are a professional English (en) to Chinese (zh) translator. Your goal is to accurately convey the meaning and nuances of the original English text while adhering to Chinese grammar, vocabulary, and cultural sensitivities.
Produce only the Chinese translation, without any additional explanations or commentary. Please translate the following English text into Chinese:

"""


def local(body):
    config = body.get('config', {})
    url = urlparse(config.get('baseUrl', ''))
    return (config.get('model') == MODEL and url.hostname in ('localhost', '127.0.0.1')
            and url.port == 11434 and body.get('language', '简体中文') == '简体中文')


def prompt(text):
    return [{'role': 'user', 'content': TEMPLATE + text}]


INLINE = re.compile(r'⟦F\d+⟧|\\\([\s\S]*?\\\)|(?<![\\$])\$(?![\s$])[^$\n]+?(?<!\s)\$(?!\$)')


def copy_inline(source, translate, retries=2, *, recover=False):
    """Send only prose and short references. The PDF owns the math."""
    prefix = 'M'
    while '[' + prefix in source:
        prefix += 'M'
    originals = []

    def marker(match):
        originals.append(match[0])
        return f'[{prefix}{len(originals)}]'

    # Keep adjacent glyphs together; comma-separated definitions stay distinct.
    unit = re.compile('(?:'+INLINE.pattern+r')(?:[ \t]*(?:'+INLINE.pattern+'))*')
    matches = list(unit.finditer(source))
    masked = unit.sub(marker, source)
    if not source.strip() or (originals and not re.search(r'[a-zA-Z]',unit.sub('',source))):
        return source
    if len(matches)>12:
        # Long definition lists are prone to skipped markers. Break only
        # between complete sentences, never inside a protected expression.
        boundaries=[m.end() for m in re.finditer(r'[.!?]\s+(?=[A-Z])',source)
                    if matches[3].end()<=m.end()<=matches[-4].start()
                    and not any(x.start()<m.end()<x.end() for x in matches)]
        if boundaries:
            mid=matches[len(matches)//2].start()
            split=min(boundaries,key=lambda pos:abs(pos-mid))
            return (copy_inline(source[:split], translate, retries, recover=recover)
                    + copy_inline(source[split:], translate, retries, recover=recover))
    result = translate(masked)
    if not originals:
        return result
    token = re.compile(r'[\[［【]\s*' + prefix + r'\s*(\d+)\s*[\]］】]')
    ids = [int(i) for i in token.findall(result)]
    if sorted(ids) != list(range(1, len(originals)+1)):
        # Discard invalid output. Split around the lost variable so it never
        # enters inference, then validate the two smaller pieces independently.
        if retries and len(originals)>1:
            cut=next((m for i,m in enumerate(matches,1) if ids.count(i)!=1),None)
            if cut:
                left = copy_inline(source[:cut.start()], translate, retries-1, recover=recover)
                right = copy_inline(source[cut.end():], translate, retries-1, recover=recover)
                if not recover or not (token.search(left) or token.search(right)):
                    return left+cut[0]+right
        if recover:
            # Never guess where a missing marker belonged. Keep the original
            # spans in place and translate only the gaps, bounding model calls.
            gaps = unit.split(source)
            prose = [i for i, gap in enumerate(gaps) if re.search('[a-zA-Z]', gap)]
            if len(prose) <= 8:
                for i in prose:
                    text = translate(gaps[i].strip())
                    if not text.strip() or token.search(text) or INLINE.search(text):
                        break
                    gaps[i] = text
                else:
                    return ''.join(gap + expr for gap, expr in zip(gaps, originals)) + gaps[-1]
        raise ValueError('译文未完整保留行内公式，已保留原结果。')
    return token.sub(lambda m: originals[int(m[1])-1], result)


def chinese(text):
    count = len(re.findall(r'[\u4e00-\u9fff]', text))
    return count > 0 and count * 3 > len(re.findall('[a-zA-Z]', text))


def chunks(text, limit=2400):
    # Only break at whitespace outside citation groups and math.
    atom = r'\\\(.*?\\\)|\[[^\]]*\]|\$[^$]+\$|\S'
    words = re.findall('(?:'+atom+')+', text, re.S)
    pending = ''
    for word in words:
        if len(word) > limit:
            raise ValueError('单个公式或连续文本过长，请手动切分。')
        if len(pending)+len(word)+1 > limit:
            cut = max((m.end() for m in re.finditer(r'[.?!]\s', pending)), default=len(pending))
            yield pending[:cut].strip()
            pending = pending[cut:]
            if len(pending)+len(word)+1 > limit:
                yield pending.strip()
                pending = ''
        pending = (pending+' '+word).strip()
    if pending:
        yield pending

