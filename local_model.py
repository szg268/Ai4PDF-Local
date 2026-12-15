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

