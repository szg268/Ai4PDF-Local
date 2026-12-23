"""Repair text blocks interrupted by inline fractions; keep stored IDs intact.

This is a derived reading/translation view. It never rewrites document.json or
state.json, and never assigns an old translation to a changed paragraph.
"""
from collections import Counter, defaultdict
from base64 import b64encode
from hashlib import sha256
import re
import secrets
from statistics import median

import pymupdf as fitz
from pdf_geometry import infer_gutter, column_of, visible_drawings
from inline_math import tex_chars

MATH = re.compile(r'CMMI|CMSY|CMBX|MSAM|MSBM|MATH|SYMBOL', re.I)
SYMBOLS = {'∈':r'\in ', '×':r'\times ', '−':'-', '≤':r'\le ', '≥':r'\ge ',
           'ℝ':r'\mathbb{R}', 'ℂ':r'\mathbb{C}', '{':r'\{', '}':r'\}',
           '∂':r'\partial ', '∆':r'\Delta ', '→':r'\to ', 'ℜ':r'\Re ', 'ℑ':r'\Im '}
OPERATORS = re.compile(r'^(?:Var|Cov|Re|Im|lim|sin|cos|tan|log|exp|max|min)\(?$')


def extension_glyphs(page):
    """Decode legacy CMEX codes only when the embedded font confirms them.

    A literal p is not a square root. In some Type 1 PDFs the font's Encoding
    maps code 112 to radicalbig, while text extraction exposes that code as p.
    Unknown fonts/encodings are deliberately left untouched.
    """
    result={}
    names={'radical':'√','bracketleft':'[','bracketright':']',
           'parenleft':'(','parenright':')','braceleft':'{','braceright':'}'}
    for xref,_,_,name,*_ in page.get_fonts():
        if not re.search(r'CMEX',name,re.I):continue
        try:
            if page.parent.xref_get_key(xref,'ToUnicode')[0]!='null':continue
            data=page.parent.extract_font(xref)[3].split(b'currentfile eexec')[0]
        except (ValueError,RuntimeError):continue
        for code,glyph in re.findall(rb'dup\s+(\d+)\s+/([A-Za-z]+)\s+put',data):
            base=re.sub(r'(?:bigg?|Bigg?)$', '',glyph.decode('ascii'))
            if base in names:result[(name.split('+')[-1],chr(int(code)))]=names[base]
    return result


def plain(line):
    return ''.join(s['text'] for s in line['spans']).strip()


def key(line):
    return tuple(round(v,2) for v in line['bbox']), plain(line)


def normalize(text):
    text=re.sub(r'(\w)-\s*\n(\w)',r'\1\2',text)
    return re.sub(r'\s+',' ',text).strip()


def join_rows(texts):
    result=''
    for text in texts:
        tail=re.search(r'\\\(((?:(?!\\\)).)*)\\\)$',result)
        if tail and text.startswith(r'\(') and (tail[1].count('(')>tail[1].count(')')
                                               or re.search(r'[+=/−-]\s*$',tail[1])):
            result=result[:-2]+text[2:]
        else:result+='\n'+text
    return normalize(result)


def rect(items):
    r=fitz.Rect(items[0]['bbox'])
    for item in items[1:]:r|=fitz.Rect(item['bbox'])
    return r


def raw_lines(page, preserve_images=False):
    result=[];glyphs=extension_glyphs(page)
    flags=fitz.TEXTFLAGS_RAWDICT
    if not preserve_images:
        flags &= ~fitz.TEXT_PRESERVE_IMAGES
    for block in page.get_text('rawdict',flags=flags)['blocks']:
        for line in block.get('lines',[]):
            line=dict(line,spans=[s|{'text':''.join(c['c'] for c in s['chars'])} for s in line['spans']])
            for span in line['spans']:
                for char in span['chars']:
                    char['glyph']=glyphs.get((span['font'].split('+')[-1],char['c']),char['c'])
            if plain(line) and abs(line['dir'][0]-1)<.01:result.append(line)
    return result


def math_bars(page):
    return [fitz.Rect(d['rect']) for d in visible_drawings(page)
            if d['type']=='s' and d['rect'].height<.5 and 2<d['rect'].width<page.cropbox.width*.5]


def radical_bar(char,bars,size):
    if char.get('glyph',char['c'])!='√':return None
    box=fitz.Rect(char['bbox'])
    choices=[b for b in bars if abs(b.x0-box.x1)<size*.2
             and abs(b.y0-char['origin'][1])<size*.35]
    return min(choices,key=lambda b:abs(b.x0-box.x1)) if choices else None


def visual_rows(lines,size,gutter,bars=()):
    seeds=[];small=[]
    for line in lines:
        spans=[s for s in line['spans'] if s['text'].strip()]
        main=[c for s in spans if s['size']>=size*.88 for c in s['chars']
              if c['c'].strip() and c.get('glyph',c['c'])!='√' and not re.search('CMEX',s['font'],re.I)]
        if not main:small.append(line);continue
        baseline=median(c['origin'][1] for c in main)
        col=column_of(fitz.Rect(line['bbox']),gutter)
        row=next((r for r in seeds if r['column']==col and abs(r['baseline']-baseline)<.65),None)
        if row:row['lines'].append(line)
        else:seeds.append({'baseline':baseline,'column':col,'lines':[line]})
    for line in small:
        box=fitz.Rect(line['bbox']);col=column_of(box,gutter)
        options=[]
        roots=[(c,radical_bar(c,bars,size)) for s in line['spans'] for c in s['chars'] if c.get('glyph',c['c'])=='√']
        for row in seeds:
            b=rect(row['lines']);y=row['baseline']
            # A spanning prose row owns scripts inside its horizontal extent,
            # even when their small boxes fall on one side of an inferred gutter.
            # Keep separate column rows isolated; do not extend a spanning row
            # sideways to capture neighboring text.
            same_row_column=row['column']==col or (row['column']==-1 and b.x0<=box.x0 and box.x1<=b.x1+.5)
            roof_match=any(bar is not None and bar.y0<y<bar.y0+size*1.3
                           and b.x0<=bar.x1 and b.x1>=bar.x0 for _,bar in roots)
            if roof_match:
                options.append((-1,row));continue
            if roots and any(bar is not None for _,bar in roots):continue
            if (same_row_column and y-size*1.25<=box.y0 and box.y1<=y+size*.55
                    and box.x0>=b.x0-size*.5 and box.x1<=b.x1+size*2):
                options.append((abs((box.y0+box.y1)/2-(y-size*.35)),row))
        if options:min(options,key=lambda item:item[0])[1]['lines'].append(line)
        else:seeds.append({'baseline':box.y1,'column':col,'lines':[line]})
    # An inferred gutter may pass through an inline expression in a full-width
    # sentence. Bridge only a sub-character gap with explicit math evidence;
    # real columns and unrelated text on the same baseline stay apart.
    changed=True
    while changed:
        changed=False
        for left in list(seeds):
            a=rect(left['lines'])
            for right in list(seeds):
                b=rect(right['lines'])
                if left is right or left['column']==right['column'] or abs(left['baseline']-right['baseline'])>=.65:continue
                if not -.5<=b.x0-a.x1<=size*.95:continue
                bridge=any((c.get('glyph',c['c'])=='√' or c.get('glyph',c['c'])!=c['c'])
                           and a.x1-size<=c['bbox'][0]<=b.x0+size
                           for l in left['lines']+right['lines'] for s in l['spans'] for c in s['chars'])
                # A table elsewhere on the page can establish a false gutter
                # through a tightly adjacent indexed set, e.g. {I_i^train,L_i}.
                # At least one fragment must span that gutter; require a much
                # tighter gap than a column gap and a math-font glyph at the join.
                if not bridge and -1 in (left['column'],right['column']) and b.x0-a.x1<size*.25:
                    bridge=any(MATH.search(s['font']) and c['c'].strip()
                               and a.x1-size*.7<=c['bbox'][0]<=b.x0+size*.7
                               for l in left['lines']+right['lines'] for s in l['spans'] for c in s['chars'])
                    # If font decoding is incomplete, serialization will reject
                    # this row. Keep the existing equation fallback instead of
                    # promoting its unrenderable fragments into prose.
                    if bridge and any(re.search(r'[\x00-\x08\x0b\x0c\x0e-\x1f]',c.get('glyph',c['c']))
                                      for l in left['lines']+right['lines'] for s in l['spans'] for c in s['chars']):
                        bridge=False
                if not bridge:continue
                left['lines']+=right['lines'];left['column']=column_of(a|b,gutter)
                seeds.remove(right);changed=True;break
            if changed:break
    # A radical can be emitted at the end of the previous PDF text line even
    # though its roof and operand are on the next one. Move only that glyph;
    # retain original line keys so paragraph ownership remains auditable.
    for row in seeds:
        row['bridges']=set();row['extra_chars']=[];row['omit_chars']=set()
    for row in seeds:
        for line in row['lines']:
            for span in line['spans']:
                for char in span['chars']:
                    bar=radical_bar(char,bars,size)
                    if bar is None or bar.y0<row['baseline']<bar.y0+size*1.3:continue
                    choices=[r for r in seeds if bar.y0<r['baseline']<bar.y0+size*1.3
                             and rect(r['lines']).x0<=bar.x1 and rect(r['lines']).x1>=bar.x0]
                    if len(choices)==1:
                        target=choices[0];row['omit_chars'].add(id(char))
                        target['extra_chars'].append((span,char));target['bridges'].add(key(line))
    return seeds


def math_tex(tokens):
    """Serialize a math run, including scripts inside a fraction/root operand."""
    tex='';base=None;scripts={}
    def flush():
        nonlocal tex,scripts
        for side,group in scripts.items():tex+=side+'{'+math_tex(group)+'}'
        scripts={}
    for token in tokens:
        side=None
        if base and token['size']<=base['size']*.85:
            delta=token['origin'][1]-base['origin'][1]
            side='^' if delta<-base['size']*.1 else '_' if delta>base['size']*.1 else None
        if side:
            # Super- and subscripts often share x coordinates. Sorting by x
            # interleaves them; collect both sides until the next base glyph.
            scripts.setdefault(side,[]).append(token)
        else:
            flush();tex+=token['tex'];base=token
    flush()
    return tex


def math_char(c):
    if c in '%&#$':return '\\'+c
    value=SYMBOLS.get(c, tex_chars(c))
    return value+' ' if re.fullmatch(r'\\[A-Za-z]+',value) else value


def row_text(row,bars,size):
    chars=[]
    pairs=[(s,c) for l in row['lines'] for s in l['spans'] for c in s['chars']
           if id(c) not in row.get('omit_chars',set())]+row.get('extra_chars',[])
    for span,c in pairs:
        glyph=c.get('glyph',c['c'])
        roman_script=bool(re.search(r'CMR',span['font']) and span['size']<=size*.85 and re.fullmatch(r'[A-Za-z ]{1,16}',span['text']))
        operator=bool(re.search(r'CMR',span['font']) and OPERATORS.fullmatch(span['text'].strip()))
        decoded_extension=bool(re.search('CMEX',span['font'],re.I) and (glyph!=c['c'] or glyph in '[](){}√'))
        math=(bool(MATH.search(span['font'])) or decoded_extension or roman_script or bool(re.search(r'CMR',span['font']) and not re.search(r'[A-Za-z]{3}',span['text']))
              or operator or bool(span.get('flags',0)&2 and re.fullmatch(r'[A-Za-z0-9αβγδθλμσφωΔΣΩ]',span['text'].strip())))
        tex=r'\mathrm{'+glyph+'}' if (roman_script or operator) and glyph.isalpha() else math_char(glyph)
        origin=c['origin']
        if glyph!=c['c'] and glyph in '[](){}':origin=(origin[0],row['baseline'])
        chars.append(c|{'c':glyph,'origin':origin,'size':span['size'],
                        'math':(math or glyph in SYMBOLS or glyph=='√') and bool(glyph.strip()),'tex':tex})
    taken=set();units=[];complex_math=False
    # Real horizontal PDF strokes distinguish a fraction from adjacent scripts.
    for bar in bars:
        if not rect(row['lines']).intersects(bar+(-.1,-size,.1,size)):continue
        above=[];below=[]
        for i,c in enumerate(chars):
            b=fitz.Rect(c['bbox']);cx=(b.x0+b.x1)/2;cy=(b.y0+b.y1)/2
            if i in taken or not c['math'] or c['size']>size*.85 or not bar.x0-.3<=cx<=bar.x1+.3:continue
            if bar.y0-size*.85<cy<bar.y0:above.append(i)
            if bar.y0<cy<bar.y0+size*.85:below.append(i)
        if not above or not below:continue
        if any(chars[i]['size']>size*.7 for i in above+below):continue
        a=math_tex([chars[i] for i in sorted(above,key=lambda i:chars[i]['bbox'][0])])
        b=math_tex([chars[i] for i in sorted(below,key=lambda i:chars[i]['bbox'][0])])
        taken.update(above+below)
        units.append({'c':'','tex':r'\frac{'+a+'}{'+b+'}','math':True,'size':size*.7,
                      'origin':(bar.x0,bar.y0+size*.175),'bbox':list(rect([chars[i] for i in above+below]))})
        complex_math=True
    # The radical roof defines the entire operand, including subscripts and
    # operators. Font-backed glyph decoding above avoids interpreting prose p.
    for i,c in enumerate(chars):
        bar=radical_bar(c,bars,size)
        if i in taken or bar is None:continue
        operands=[j for j,d in enumerate(chars) if j not in taken and j!=i and d['math']
                  and bar.x0-.4<=(d['bbox'][0]+d['bbox'][2])/2<=bar.x1+.4
                  and bar.y0<d['origin'][1]<bar.y0+size*1.6]
        if not operands:continue
        if any(d['c'].strip() and not d['math'] and bar.x0<=(d['bbox'][0]+d['bbox'][2])/2<=bar.x1
               and bar.y0<d['origin'][1]<bar.y0+size*1.6 for d in chars):continue
        taken.update([i]+operands)
        operand=sorted((chars[j] for j in operands),key=lambda d:(d['bbox'][0],d['origin'][1]))
        units.append(c|{'c':'','tex':r'\sqrt{'+math_tex(operand)+'}', 'math':True,
                         'origin':(c['origin'][0],row['baseline']),
                         'bbox':list(rect([c]+operand))})
        complex_math=True
    # A hat is drawn above, and may be emitted before or after its base glyph.
    for i,c in enumerate(chars):
        if i in taken or c['c'] not in ('ˆ','^','¯','˜'):continue
        a=fitz.Rect(c['bbox'])
        options=[(j,d) for j,d in enumerate(chars) if j not in taken and j!=i and d['math']
                 and re.fullmatch(r'[A-Za-z]',d['c']) and a.x0<d['bbox'][2] and d['bbox'][0]<a.x1
                 and (0 if c['c']=='˜' else .5)<d['origin'][1]-c['origin'][1]<size*.8]
        if len(options)==1:
            j,d=options[0];taken.update((i,j))
            units.append(d|{'tex':{'¯':r'\bar','˜':r'\tilde'}.get(c['c'],r'\hat')+'{'+d['tex']+'}'})
    units.extend(c for i,c in enumerate(chars) if i not in taken)
    units.sort(key=lambda c:(c['bbox'][0],c['origin'][1]))
    spaced=[]
    for unit in units:
        if (spaced and not spaced[-1]['c'].isspace() and not unit['c'].isspace()
                and not (spaced[-1]['math'] and unit['math'])
                and unit['bbox'][0]-spaced[-1]['bbox'][2]>size*.24):
            spaced.append(unit|{'c':' ','math':False})
        spaced.append(unit)
    units=spaced
    # Whitespace inside math may have the preceding script's baseline. It is
    # spacing, never a mathematical operand or a boundary between exponents.
    chunks=[];index=0
    while index<len(units):
        u=units[index]
        if not u['math']:
            chunks.append(u['c']);index+=1;continue
        run=[u];index+=1
        while index<len(units):
            next_unit=units[index]
            if next_unit['math'] and next_unit['bbox'][0]-run[-1]['bbox'][2]<size*.9:
                run.append(next_unit);index+=1
            elif next_unit['c'].isspace() and index+1<len(units) and units[index+1]['math']:
                index+=1
            else:break
        tex=math_tex(run)
        if any(t['size']<size*.85 and (t['c']=='×' or t['tex'].startswith('\\frac')) for t in run):complex_math=True
        chunks.append(r'\('+tex.strip()+r'\)')
    return ''.join(chunks).strip(),complex_math


def inline_images(page, rows, size, gutter):
    """Some journals embed variables as small bitmap glyphs between words."""
    if page.rotation:
        return {}
    images = [fitz.Rect(i['bbox']) for i in page.get_image_info()
              if i['width'] >= 4 and i['height'] >= 4]
    small = [b for b in images if 0 < b.width <= size*9 and 0 < b.height <= size*1.8]
    if not small:
        return {}
    # Only attach to a nearby prose baseline in the same column. No independent
    # image rows, diagrams or display equations are sent to the translator.
    prose = [(r,rect(r['lines'])) for r in rows
             if re.search(r'[A-Za-z]{3}', ' '.join(map(plain,r['lines'])))]
    for box in small:
        center=(box.y0+box.y1)/2
        choices=[(abs(center-(r['baseline']-.32*size)),r) for r,b in prose
                 if column_of(box,gutter)==r['column']
                 and b.x0-10*size < box.x0 and box.x1 < b.x1+10*size
                 and r['baseline']-size < center < r['baseline']+.36*size]
        if choices:
            min(choices,key=lambda v:v[0])[1].setdefault('glyphs',[]).append(box)
    clips={}
    display=None
    for r in rows:
        if not r.get('glyphs'):
            continue
        letters=[fitz.Rect(c['bbox']) for line in r['lines'] for s in line['spans']
                 for c in s['chars'] if c['c'].strip()]
        groups=[]
        for b in sorted(r['glyphs'],key=lambda b:b.x0):
            if any(c.x0 < (b.x0+b.x1)/2 < c.x1 for c in letters):
                continue
            if (groups and b.x0-groups[-1].x1 < size*.72 and
                    not any(groups[-1].x1 < (c.x0+c.x1)/2 < b.x0 for c in letters)):
                groups[-1] |= b
            else:
                groups.append(b)
        for b in groups:
            if b.width>size*10 or len(clips)>=256:
                continue
            if min(min(abs(c.x1-b.x0),abs(c.x0-b.x1)) for c in letters)>size:
                continue
            display=display or page.get_displaylist()
            pix=display.get_pixmap(matrix=fitz.Matrix(5,5),clip=b,alpha=False)
            if not pix.width or not pix.height:
                continue
            marker=f'⟦F{len(clips)+1}⟧'
            clips[marker]={'png':b64encode(pix.tobytes('png')).decode('ascii'),
                           'height':round(b.height/size,3)}
            r['extra_chars'].append(({'font':'Bitmap','size':size,'text':marker},
                                     {'c':marker,'bbox':list(b),'origin':(b.x0,r['baseline'])}))
            r['has_images']=True
    return clips


def structured_paragraphs(pdf,paragraphs,fresh,analyses):
    by_page=defaultdict(list);locations=defaultdict(list)
    for p in fresh:locations[(p['page'],p['text'])].append(p)
    for p in paragraphs:by_page[p['page']].append(p)
    replacements={};removed=set()
    for number,page in enumerate(pdf,1):
        own=by_page[number];owners=defaultdict(set)
        for p in own:
            found=locations.get((number,p['text']),[])
            if found:
                for line in found.pop(0).get('_lines',[]):owners[key(line)].add(p['id'])
        kinds=analyses[number-1][1]
        # Match the line boundaries of extract(), including splits at bitmap variables.
        lines=[l for l in raw_lines(page, preserve_images=True) if kinds.get(key(l),'text') in ('text','page-marker') and owners[key(l)]]
        samples=[s['size'] for l in lines for s in l['spans'] if len(s['text'].strip())>25]
        if not samples:continue
        size=median(samples)
        gutter=infer_gutter([l['bbox'] for l in lines if len(plain(l))>40],page.cropbox.width,minimum=1)
        bars=math_bars(page)
        rows=visual_rows(lines,size,gutter,bars)
        clips=inline_images(page,rows,size,gutter)
        parent={p['id']:p['id'] for p in own}
        def root(pid):
            while parent[pid]!=pid:pid=parent[pid]
            return pid
        for row in rows:
            ids=set().union(*(owners[k] for k in [key(l) for l in row['lines']]+list(row['bridges'])))
            row['ids']=ids
            # Display equations and short math labels do not become prose.
            words=re.findall(r'[A-Za-z]{3,}',' '.join(plain(l) for l in row['lines']))
            if (len(words)>=4 or row.get('has_images')) and not any(len(owners[key(l)])>1 for l in row['lines']):
                first=next(iter(ids))
                for pid in ids:parent[root(pid)]=root(first)
        if clips:
            # A variable can start the next line, or end a line just before its
            # definition. Keep the two halves together in the same column.
            ordered=sorted(rows,key=lambda r:(r['column'],r['baseline']))
            for a,b in zip(ordered,ordered[1:]):
                if (a['column']!=b['column'] or not a['ids'] or not b['ids']
                        or not (a.get('has_images') or b.get('has_images'))
                        or not size*.75<b['baseline']-a['baseline']<size*1.65):
                    continue
                before=row_text(a,bars,size)[0]
                after=row_text(b,bars,size)[0]
                if (re.search(r'(?:\bis|\bare|\bLet|⟧)$',before)
                        and re.match(r'^(?:⟦|[a-z])',after)
                        and abs(rect(a['lines']).x0-rect(b['lines']).x0)<size*4):
                    parent[root(next(iter(b['ids'])))]=root(next(iter(a['ids'])))
        groups=defaultdict(list)
        for p in own:groups[root(p['id'])].append(p)
        for members in groups.values():
            ids={p['id'] for p in members}
            if not all(p.get('translatable',True) for p in members):continue
            own_rows=[r for r in rows if r['ids']<=ids and r['ids']]
            if not own_rows:continue
            own_rows.sort(key=lambda r:r['baseline'])
            entries=[];has_complex=False
            for row in own_rows:
                text,complex_math=row_text(row,bars,size);has_complex|=complex_math
                spans=[s for l in row['lines'] for s in l['spans'] if s['text'].strip()]
                bold=bool(spans and all(s.get('flags',0)&16 for s in spans) and min(s['size'] for s in spans)>size*1.03)
                numbered=bool(re.match(r'^\d+(?:\.\d+)*\s+\S',text))
                continuation=bool(bold and not numbered and entries and entries[-1]['heading'])
                heading=bold and (numbered or continuation)
                entries.append({'text':text,'row':row,'heading':heading,'continuation':continuation})
            has_heading=any(e['heading'] for e in entries) and (any(not e['heading'] for e in entries) or sum(e['heading'] and not e['continuation'] for e in entries)>1)
            prose=' '.join(p['translationSource'] for p in members)
            if not (has_heading or any(r.get('has_images') for r in own_rows) or len(re.findall(r'[A-Za-z]{3,}',prose))>=4 and (len(members)>1 or has_complex)):continue
            if any(re.search(r'[\x00-\x08\x0b\x0c\x0e-\x1f]',e['text']) for e in entries):continue
            # Each old line must be accounted for, except lines already excluded
            # by the formula/figure/header policy. Never silently drop prose.
            expected={key(l) for l in lines if owners[key(l)]&ids}
            actual={key(l) for e in entries for l in e['row']['lines']}
            if expected!=actual:continue
            chunks=[]
            pitches=[b['row']['baseline']-a['row']['baseline'] for a,b in zip(entries,entries[1:])
                     if not a['heading'] and not b['heading']
                     and size*.75<b['row']['baseline']-a['row']['baseline']<size*1.5]
            pitch=median(pitches) if pitches else size*1.1
            for index,entry in enumerate(entries):
                previous=entries[index-1] if index else None
                # Joining fragmented formula owners can reveal two original
                # prose paragraphs inside one extraction block. Retain a clear
                # paragraph gap, but never split merely because math is taller.
                paragraph_break=bool(len(members)>1 and previous and not previous['heading'] and not entry['heading']
                    and max(size*1.45,pitch*1.35)<entry['row']['baseline']-previous['row']['baseline']<size*3
                    and re.search(r'[.!?。！？]\s*$',previous['text']) and re.match(r'[A-Z\u3400-\u9fff]',entry['text'])
                    and abs(rect(previous['row']['lines']).x0-rect(entry['row']['lines']).x0)<size*2.5)
                if not entry['continuation'] and (entry['heading'] or not chunks or chunks[-1][0]['heading'] or paragraph_break):chunks.append([])
                chunks[-1].append(entry)
            output=[]
            for chunk in chunks:
                source=join_rows([e['text'] for e in chunk])
                identity='|'.join(sorted(ids))+'|'+source
                bbox=list(rect([l for e in chunk for l in e['row']['lines']]))
                level=min(4,source.split()[0].count('.')+2) if chunk[0]['heading'] else 0
                logical_lines=[{'bbox':list(rect(e['row']['lines'])),'spans':[{'text':e['text'],'font':'Structured','size':size}]} for e in chunk]
                output.append({'id':f's{number}-'+sha256(identity.encode()).hexdigest()[:20], 'page':number,'text':source,
                               'bbox':bbox,'translatable':True,'translationKind':'text','translationSource':source,
                               'translationSourceHash':sha256(source.encode()).hexdigest(),'inlineMath':[],
                               'structured':True,'sourceParagraphIds':sorted(ids),'headingLevel':level,'_lines':logical_lines})
                if '⟦F' in source:
                    output[-1]['inlineClips']={k:v for k,v in clips.items() if k in source}
            replacements[members[0]['id']]=output;removed|=ids-{members[0]['id']}
    return [q for p in paragraphs if p['id'] not in removed for q in replacements.get(p['id'],[p])]


def protect_formulas(source):
    """Let the model translate prose while math remains byte-for-byte intact."""
    formulas={};nonce=secrets.token_hex(6)
    def replace(match):
        token=f'AI4PDF_MATH_{nonce}_{len(formulas)}'
        formulas[token]=match[0]
        return token
    return re.sub(r'\\\([\s\S]*?\\\)',replace,source),formulas


def restore_formulas(text,formulas):
    if not formulas:return text
    # These markers are a protocol, not words. Adjacent formulas (and formulas
    # touching prose) need no word boundary. Read the full numeric ID greedily
    # so marker 1 cannot accidentally match marker 10.
    marker=r'AI4PDF_MATH_[a-f0-9]{12}_[0-9]+(?![0-9_]|\\_)'
    escaped=r'AI4PDF(?:\\)?_MATH(?:\\)?_[a-f0-9]{12}(?:\\)?_[0-9]+(?![0-9_]|\\_)'
    text=re.sub(escaped,lambda match:match[0].replace(r'\_','_'),text)
    if Counter(re.findall(marker,text))!=Counter({token:1 for token in formulas}):
        raise ValueError('翻译未完整保留公式，请重新翻译此段或更换模型。')
    # Strip formatting only when its entire content is one or more validated
    # markers. Leave surrounding prose, code and unrelated math untouched.
    content=r'\s*(?:(?:'+marker+r')\s*)+'
    for left,right in ((r'\(',r'\)'),(r'\[',r'\]'),('$$','$$'),('$','$'),('`','`')):
        text=re.sub(re.escape(left)+'('+content+')'+re.escape(right),lambda match:match[1],text)
    return re.sub(marker,lambda match:formulas[match[0]],text)
