"""Identify prose to translate without rebuilding or renumbering PDF paragraphs.

All geometry stays in MuPDF's unrotated page coordinates. Formula/figure regions
also act as indivisible obstacles in the bilingual page partitioner.
"""
from collections import defaultdict, deque
from statistics import median
import hashlib
import re
import pymupdf as fitz
from pdf_geometry import infer_gutter, column_of
from table_regions import TABLE_CAPTION, captioned_tables
from figure_regions import CAPTION, figure_regions
from inline_math import inline_math

VERSION = 15
MATH_FONT = re.compile(r'(?:CMMI|CMSY|CMEX|MSAM|MSBM|MATH|SYMBOL|MTEX|STIX.*(?:SY|EX))', re.I)
EQUATION_NUMBER = re.compile(r'^\s*[（(]\s*\d{1,3}[a-z]?\s*[）)]\s*[,.;]?\s*$', re.I)


def normalized(text):
    text = re.sub(r'(\w)-\s*\n(\w)', r'\1\2', text)
    return re.sub(r'\s+', ' ', text).strip()


def line_key(line):
    return tuple(round(v, 2) for v in line['bbox']), ''.join(s['text'] for s in line['spans']).strip()


def near(a, b, dx, dy):
    return a.x0 <= b.x1+dx and b.x0 <= a.x1+dx and a.y0 <= b.y1+dy and b.y0 <= a.y1+dy


def union_regions(rects, dx=0, dy=0, gutter=None):
    result = []
    for source in rects:
        box = fitz.Rect(source)
        i = 0
        while i < len(result):
            if column_of(box,gutter) == column_of(result[i],gutter) and near(box, result[i], dx, dy):
                box |= result.pop(i); i = 0
            else:
                i += 1
        result.append(box)
    return result


def formula_line(line):
    text = ''.join(s['text'] for s in line['spans']).strip()
    if not text:
        return False
    if re.search(r'https?://|www\.|@',text) or re.fullmatch(r'[\s\d.,%±+\-−–()]+',text):
        return False
    # Some tagged PDFs expose fragments of LaTeX as glyphs' ActualText. A long
    # English sentence inside a cases environment is still part of the equation.
    if re.search(r'\\\s*(?:label|tag|begin|end)\s*\{', text):
        return True
    total = sum(len(s['text'].strip()) for s in line['spans']) or 1
    def math_span(s):
        return bool(MATH_FONT.search(s['font']) or re.search('CMBX',s['font'],re.I) and len(s['text'].strip())<=2)
    math = sum(len(s['text'].strip()) for s in line['spans'] if math_span(s))
    largest=max((s.get('size',10) for s in line['spans']),default=10)
    # Roman words in small subscripts (e.g. S_fgc-global) are math labels,
    # not evidence of a prose sentence. Main-line prose still takes priority.
    plain = ' '.join(s['text'] for s in line['spans'] if not math_span(s)
                     and not (math/total>.1 and s.get('size',largest)<largest*.82))
    words = re.findall(r'[A-Za-z]{3,}', plain)
    cjk = re.findall(r'[\u3400-\u9fff]', plain)
    # Preserve prose with inline variables, references, and explanatory clauses.
    functions={w.lower() for w in re.findall(r'\b([A-Za-z][A-Za-z0-9]*)\s*\(',text)}
    variables={w.lower() for w in re.findall(r'\b([A-Za-z][A-Za-z0-9_]*)\s*=',plain)}
    prose_words = [w for w in words if w.lower() not in functions|variables|{'sin','cos','tan','log','exp','max','min','lim','arg','sum','frac','sqrt','text','left','right'}]
    if re.search(r'\b(?:here|where|resulting|denotes|given|using|through|these|this)\b',plain,re.I):
        return False
    if re.search(r'\b(?:i\.\s*e\.|e\.\s*g\.)',plain,re.I):
        return False  # A prose explanation may wrap onto a short math-heavy line.
    if re.match(r'^\s*(?:we|our|the|a|an|it)\s+[A-Za-z]',plain,re.I):
        return False
    assignment=re.match(r'^[A-Za-z][A-Za-z0-9_′’\-]*(?:\([^)]*\))?\s*=',text)
    if assignment and len(cjk)<6 and (len(prose_words)<=1 or len(prose_words)<=3 and re.search(r'=\s*[A-Za-z][A-Za-z0-9_]*\(',text)):
        return True  # A displayed assignment such as MHSA(U) = Concat(...).
    if len(prose_words) >= 4 or len(cjk) >= 6 or (len(prose_words) >= 2 and sum(map(len,prose_words)) >= 9):
        return False
    if math/total >= .35:
        return True
    if re.search(r'\b(?:sin|cos|tan|log|exp|max|min|lim)\s*\(',text) and not prose_words:
        return True
    operators = re.findall(r'[=+−∑∫√±≈≠≤≥∈∞∂∇→]|\\[A-Za-z]+|[_^{}]', text)
    if operators and len(prose_words) <= 2 and len(cjk) < 3:
        return True
    return False


def weighted_font_size(lines, default=10):
    samples = sorted((span['size'],len(span['text'].strip())) for line in lines for span in line['spans'] if span['text'].strip())
    halfway = sum(weight for _,weight in samples)/2
    for size,weight in samples:
        halfway -= weight
        if halfway <= 0:
            return size
    return default


def roman_math_operator(line):
    # These labels are only excluded when adjacent to an established equation,
    # never solely because a paragraph uses a Computer Modern Roman font.
    return bool(re.fullmatch(r'[\d\s+−.,()\-]*(?:clip|sin|cos|tan|log|exp|max|min|lim)\s*',line_key(line)[1])
                and all(re.search(r'^CMR\d',s['font']) for s in line['spans'] if s['text'].strip()))


def inline_neighbor(fragment, prose):
    """Use baselines, not inflated math-font ascenders/descenders, for rows.

    CMEX brackets can report boxes several lines tall. A geometric overlap with
    the next explanatory sentence does not make them inline math in that sentence.
    Allow small raised/lowered scripts on an actual prose row.
    """
    a,b=fitz.Rect(fragment['bbox']),fitz.Rect(prose['bbox'])
    if not near(a,b,22,0):return False
    body=[s for s in prose['spans'] if not MATH_FONT.search(s['font'])
          and re.search(r'[A-Za-z]{3,}|[\u3400-\u9fff]{3,}',s['text']) and s.get('origin')]
    spans=[s for s in fragment['spans'] if s['text'].strip() and s.get('origin')]
    if not body or not spans:return False
    baseline=median(s['origin'][1] for s in body)
    size=median(s.get('size',10) for s in body)
    # Leading spaces sometimes carry a previous script's baseline; favour
    # spans containing actual glyphs at the fragment's largest font size.
    largest=max(s.get('size',size) for s in spans)
    position=median(s['origin'][1] for s in spans if s.get('size',size)>=largest*.85)
    return -size*.9<=position-baseline<=size*.55


def formula_rectangles(page, lines):
    """Match actual glyph extents without changing stored text or line keys.

    Some embedded fonts have global bounds much taller than a specific glyph.
    Outline-based bounds keep formula crops from swallowing adjacent prose.
    Ambiguous or unmatched text keeps its original, conservative rectangle.
    """
    flags=fitz.TEXTFLAGS_DICT & ~fitz.TEXT_PRESERVE_IMAGES
    precise=getattr(fitz,'TEXT_ACCURATE_BBOXES',0)
    if not precise:return {line_key(l):fitz.Rect(l['bbox']) for l in lines}
    def identity(line):
        return tuple((s['text'],s['font'],tuple(round(v,3) for v in s.get('origin',()))) for s in line['spans'])
    actual=defaultdict(list)
    for block in page.get_text('dict',flags=flags|precise)['blocks']:
        for line in block.get('lines',[]):actual[identity(line)].append(line['bbox'])
    result={}
    for line in lines:
        matches=actual[identity(line)];box=fitz.Rect(line['bbox'])
        if len(matches)==1:
            candidate=fitz.Rect(matches[0])
            if not candidate.is_empty and not candidate.is_infinite:box=candidate
        result[line_key(line)]=box
    return result


def margin_pattern(text):
    """Ignore changing page numbers, including opposite odd/even placement."""
    text = normalized(text).casefold()
    number = r'(?:\d+|[ivxlcdm]+)'
    text = re.sub(r'^(?:page\s+)?'+number+r'\b(?:\s+(?:of|/)\s*\d+)?[\s|·–—-]*','',text)
    text = re.sub(r'\s+(?:page\s+)?'+number+r'(?:\s*(?:of|/)\s*\d+)?\s*$','',text)
    return text.strip() or '#'


def mark_running_margins(pdf, analyses):
    """Recognize recurring outer rows, not everything near the top of a page.

    Require a gap to body text, compatible size/style, recurrence on separate
    pages, and the same vertical position. The first-page title and body headings
    therefore remain prose even when they contain the running header's words.
    """
    body_lines = [line for page,(lines,kinds,_) in zip(pdf,analyses) for line in lines
                  if kinds[line_key(line)] == 'text' and len(line_key(line)[1]) >= 35
                  and page.cropbox.height*.18 < line['bbox'][1] < page.cropbox.height*.82]
    body_size = weighted_font_size(body_lines)
    patterns = defaultdict(list)
    for index,(page,(lines,kinds,_)) in enumerate(zip(pdf,analyses)):
        height = page.cropbox.height
        page_body = [line for line in lines if kinds[line_key(line)] == 'text' and len(line_key(line)[1]) >= 35
                     and height*.18 < line['bbox'][1] < height*.82]
        font_size = weighted_font_size(page_body,body_size)
        rows = []
        for line in sorted(lines,key=lambda line:(line['bbox'][1],line['bbox'][0])):
            if abs(line.get('dir',(1,0))[0]) < .9:
                continue  # Vertical margin stamps are not running header rows.
            rect = fitz.Rect(line['bbox'])
            if rows and abs((rect.y0+rect.y1)/2-(rows[-1]['rect'].y0+rows[-1]['rect'].y1)/2) < min(rect.height,rows[-1]['rect'].height)*.4:
                rows[-1]['rect'] |= rect; rows[-1]['lines'].append(line)
            else:
                rows.append({'rect':rect,'lines':[line]})
        for side in ('header','footer'):
            for count in range(1,min(3,len(rows)-1)+1):
                outer = rows[:count] if side=='header' else rows[-count:]
                rect = fitz.Rect(outer[0]['rect'])
                for row in outer[1:]:rect |= row['rect']
                if (side=='header' and rect.y1 > height*.18) or (side=='footer' and rect.y0 < height*.82) or rect.height > height*.055:
                    break
                members = [line for row in outer for line in sorted(row['lines'],key=lambda line:line['bbox'][0])]
                if any(kinds[line_key(line)] not in ('text','page-marker') for line in members):
                    break
                spans = [span for line in members for span in line['spans'] if span['text'].strip()]
                largest = max(span['size'] for span in spans)
                if largest > max(font_size,body_size)*1.08 or any((span.get('flags',0)&16 or re.search(r'bold|sfbx|cmbx',span['font'],re.I)) and span['size'] >= font_size*.98 for span in spans):
                    break
                gap = rows[count]['rect'].y0-rect.y1 if side=='header' else rect.y0-rows[-count-1]['rect'].y1
                if gap < max(6,largest*.8):
                    continue
                text = ' '.join(line_key(line)[1] for line in members)
                if len(text) > 220:
                    break
                pattern = margin_pattern(text)
                patterns[(side,pattern)].append({'page':index,'position':rect.y0/height,'size':largest,'lines':members})
                break
    for (side,pattern),candidates in patterns.items():
        for candidate in candidates:
            peers = {other['page'] for other in candidates if abs(other['position']-candidate['position']) <= .012
                     and abs(other['size']-candidate['size']) <= 1}
            if len(peers) < 2 and pattern != '#':
                continue
            kinds = analyses[candidate['page']][1]
            for line in candidate['lines']:
                kinds[line_key(line)] = side


def page_policy(page):
    lines = [line for block in page.get_text('dict', flags=fitz.TEXTFLAGS_DICT & ~fitz.TEXT_PRESERVE_IMAGES)['blocks']
             if block['type'] == 0 for line in block['lines'] if line_key(line)[1]]
    bounds = fitz.Rect(0, 0, page.cropbox.width, page.cropbox.height)
    tables, table_regions, table_captions = captioned_tables(page,lines)
    body_size=weighted_font_size([line for line in lines if len(line_key(line)[1])>=40])
    figures=figure_regions(page,lines,body_size)
    formula_boxes=formula_rectangles(page,lines)
    kinds = {}
    for line in lines:
        key = line_key(line); r = fitz.Rect(line['bbox']); text = key[1]
        if CAPTION.match(text) or TABLE_CAPTION.match(text) or key in table_captions:
            kind = 'text'
        elif any((r & region).get_area() >= r.get_area()*.7 for region in tables):
            kind = 'table'
        elif any((r & region).get_area() >= r.get_area()*.7 for region in figures):
            kind = 'figure'
        elif formula_line(line):
            kind = 'formula'
        elif text.isdigit() and (r.y0 < bounds.height*.15 or r.y1 > bounds.height*.85):
            kind = 'page-marker'
        else:
            kind = 'text'
        kinds[key] = kind
    # A subscript may be extracted as its own line next to prose. Its geometry
    # must not turn the containing explanatory paragraph into an equation.
    prose_lines = [line for line in lines if kinds[line_key(line)] == 'text'
                   and (len(re.findall(r'[A-Za-z]{3,}',line_key(line)[1])) >= 3 or len(re.findall(r'[\u3400-\u9fff]',line_key(line)[1])) >= 6)]
    gutter = infer_gutter([line['bbox'] for line in prose_lines if len(line_key(line)[1]) >= 35],bounds.width,minimum=3)
    def same_column(a,b):
        return column_of(a,gutter)==column_of(b,gutter)
    # Reassemble physical prose rows before classifying math fragments. This
    # also follows chains of adjacent inline fractions beyond the first 20
    # characters, without reaching a display equation on another baseline.
    from structured_text import raw_lines,visual_rows,math_bars
    candidates=[l for l in raw_lines(page) if kinds.get(line_key(l)) in ('text','formula')]
    inline_keys=set()
    prose_keys={line_key(l) for l in prose_lines}
    for row in visual_rows(candidates,body_size,gutter,math_bars(page)):
        keys={line_key(l) for l in row['lines']}|row['bridges']
        if keys&prose_keys:
            inline_keys|=keys
    for key in inline_keys:
        if kinds.get(key)=='formula':kinds[key]='text'
    for line in lines:
        key=line_key(line);r=fitz.Rect(line['bbox'])
        if kinds[key] != 'formula' or len(key[1]) > 20:
            continue
        for prose in prose_lines:
            b=fitz.Rect(prose['bbox'])
            if same_column(r,b) and inline_neighbor(line,prose):
                kinds[key]='text';break
    # A wrapped, math-heavy line inside a prose paragraph is not a display
    # equation. Require prose immediately above AND below within the same column.
    for line in lines:
        key=line_key(line);r=fitz.Rect(line['bbox'])
        if kinds[key]!='formula' or r.width < (bounds.width if gutter is None else bounds.width/2)*.55:
            continue
        neighbors=[fitz.Rect(p['bbox']) for p in prose_lines if same_column(r,fitz.Rect(p['bbox']))]
        above=any(-1 <= r.y0-b.y1 <= 3 and min(r.x1,b.x1)-max(r.x0,b.x0) > r.width*.6 for b in neighbors)
        below=any(-1 <= b.y0-r.y1 <= 3 and min(r.x1,b.x1)-max(r.x0,b.x0) > r.width*.6 for b in neighbors)
        if above and below:
            kinds[key]='text'
    # Join superscripts, equation numbers, and isolated glyphs to their equation.
    # Use a small horizontal tolerance to avoid consuming the neighboring column.
    equations = union_regions([formula_boxes[line_key(line)] for line in lines if kinds[line_key(line)] == 'formula'], 35, 8, gutter)
    # A display operator can be separated from its operand by a full em.
    # Attach it before its limits, regardless of PDF content stream order.
    def display_operator(line):
        return roman_math_operator(line) or bool(re.fullmatch(
            r'(?:arg\s*)?(?:min|max)|lim|sup|inf', line_key(line)[1]))

    candidates = [line for line in lines if kinds[line_key(line)] == 'text' and line_key(line) not in inline_keys]
    for line in sorted(candidates, key=display_operator, reverse=True):
        key = line_key(line); text = key[1]; r = formula_boxes[key]
        operator = display_operator(line)
        short_fragment = operator or re.fullmatch(
            r'[\d\W_]{1,12}|[A-Za-z]{1,4}|[ˆ¯ˇ˘˙¨˜ˉ]+|otherwise[,.;]?'
            r'|[Α-Ωα-ω](?:\s*[A-Za-z0-9]{1,4})?|\([A-Za-zΑ-Ωα-ω]\)', text)
        equation_number = EQUATION_NUMBER.fullmatch(text) and any(same_column(r,eq) and near(r,eq,bounds.width*.4,5) for eq in equations)
        if not (short_fragment or equation_number):
            continue
        if any(same_column(r,fitz.Rect(prose['bbox'])) and inline_neighbor(line,prose)
               for prose in prose_lines if prose is not line):
            continue
        if equation_number or any(same_column(r,eq) and (
                near(r,eq,8,5) or operator and near(r,eq,1.6*body_size,0)) for eq in equations):
            kinds[key] = 'formula'; equations.append(r)
    equations = union_regions(equations,35,8,gutter)
    return lines, kinds, [{'kind':'figure','bbox':list(r)} for r in figures] + [{'kind':'formula','bbox':list(r)} for r in equations] + table_regions


def build_policy(pdf, stored, fresh):
    locations = defaultdict(deque)
    for p in fresh:
        locations[(p['page'],p['text'])].append(p)
    by_page = defaultdict(list)
    for p in stored:
        matches = locations[(p['page'],p['text'])]
        by_page[p['page']].append((p, matches.popleft() if matches else p))
    result = {'version':VERSION, 'paragraphs':{}, 'pages':[]}
    analyses = [page_policy(page) for page in pdf]
    mark_running_margins(pdf,analyses)
    for number,(lines,kinds,regions) in enumerate(analyses,1):
        result['pages'].append({'page':number,'regions':regions})
        for p,geometry in by_page[number]:
            matched = geometry.get('_lines')
            if matched is None:
                box = fitz.Rect(geometry['bbox']) if geometry.get('bbox') else None
                compact = re.sub(r'[\s-]+','',p['text'])
                matched = [line for line in lines if (not box or box.intersects(fitz.Rect(line['bbox'])))
                           and re.sub(r'[\s-]+','',line_key(line)[1]) in compact]
            skip_kinds = {'formula','figure','table','header','footer'}
            if matched and all(kinds.get(line_key(line)) == 'page-marker' for line in matched):
                skip_kinds.add('page-marker')
            skipped = [(line,kinds.get(line_key(line),'text')) for line in matched if kinds.get(line_key(line),'text') in skip_kinds]
            translatable = not matched or len(skipped) < len(matched)
            kind = 'text' if translatable else next((kind for kind in ('header','footer','table','figure','formula') if any(k==kind for _,k in skipped)),'page-marker')
            source = p['text']
            if translatable and skipped:
                # Keep IDs and original extraction intact; remove only recognized
                # non-prose lines from the text sent to the translation service.
                for line,_ in skipped:
                    fragment = normalized(line_key(line)[1])
                    source = source.replace(fragment,' ',1)
                source = normalized(source)
            if not source:
                translatable = False
            result['paragraphs'][p['id']] = {
                'translatable':translatable, 'translationKind':kind,
                'translationSource':source,
                'translationSourceHash':hashlib.sha256(source.encode()).hexdigest(),
                'inlineMath':inline_math([line for line in matched if kinds.get(line_key(line),'text') not in skip_kinds], source) if translatable else [],
            }
    from structured_text import structured_paragraphs
    enriched=[p|result['paragraphs'][p['id']] for p in stored]
    result['structuredParagraphs']=structured_paragraphs(pdf,enriched,fresh,analyses)
    return result
