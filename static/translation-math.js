import katex from '/vendor/katex/dist/katex.mjs';
import { mathToken } from './chat-markdown.js';

const symbols={'▽':'triangledown','∇':'nabla','α':'alpha','β':'beta','γ':'gamma','δ':'delta','θ':'theta','λ':'lambda','μ':'mu','σ':'sigma','φ':'phi','ω':'omega','Δ':'Delta','Σ':'Sigma','Ω':'Omega'};
const escapeRegex=text=>text.replace(/[.*+?^${}()|[\]\\]/g,'\\$&');

// Repairs are backed by this paragraph's PDF geometry, never by a blanket rule
// such as turning every "m2" in an article into a power.
function replacements(formulas) {
  const values=new Map();
  const conflicts=new Set();
  for(const {plain,tex} of formulas){
    if(values.has(plain)&&values.get(plain)!==tex)conflicts.add(plain);
    values.set(plain,tex);
  }
  for(const plain of conflicts)values.delete(plain);
  for(const [plain,tex] of [...values]){
    if(symbols[plain[0]]){
      values.set('\\'+plain,tex);
      values.set('\\'+symbols[plain[0]]+' '+plain.slice(1),tex);
    }
  }
  if(!values.size)return text=>text;
  const pattern=new RegExp('(?<![A-Za-z0-9_\\\\])('+[...values.keys()].sort((a,b)=>b.length-a.length).map(escapeRegex).join('|')+')(?![A-Za-z0-9_])','g');
  return (text,inside=false)=>text.replace(pattern,match=>inside?values.get(match):'\\('+values.get(match)+'\\)');
}

// Keep code and complete delimited formulas separate from ordinary prose.
// The same tokenizer as assistant replies also avoids dollar-price pairs.
function* tokens(text) {
  let start=0,index=0;
  while(index<text.length){
    let token;
    if(text[index]==='`'){
      const ticks=text.slice(index).match(/^`+/)[0],end=text.indexOf(ticks,index+ticks.length);
      if(end>=0)token={raw:text.slice(index,end+ticks.length),code:true};
    }else if(text[index]==='$'||text[index]==='\\')token=mathToken(text.slice(index));
    if(token){
      if(start<index)yield {raw:text.slice(start,index)};
      yield token;index+=token.raw.length;start=index;
    }else index++;
  }
  if(start<text.length)yield {raw:text.slice(start)};
}

export function formatTranslationMath(text,formulas=[]) {
  const replace=replacements(formulas);
  return [...tokens(text)].map(token=>{
    if(token.code)return token.raw;
    if(token.text===undefined)return replace(token.raw);
    // A backslash before a Unicode math glyph is invalid TeX. Keep its actual
    // symbol (▽ is triangledown; ∇ is nabla), without changing valid commands.
    const tex=replace(token.text,true).replace(/\\([▽∇αβγδθλμσφωΔΣΩ])/g,(_,symbol)=>'\\'+symbols[symbol]+' ');
    return token.raw.replace(token.text,()=>tex);
  }).join('');
}

export function renderTranslationMath(element,text,formulas=[],clips={}) {
  element.replaceChildren();
  for(const token of tokens(formatTranslationMath(text,formulas))){
    if(token.text===undefined){
      for(const part of token.raw.split(/(⟦F\d+⟧)/)){
        if(!part)continue;
        const clip=clips?.[part];
        if(!clip?.png){element.append(document.createTextNode(part));continue;}
        const img=document.createElement('img');
        img.className='inline-glyph';img.alt=part;
        img.src='data:image/png;base64,'+clip.png;
        img.style.height=clip.height+'em';
        element.append(img);
      }
      continue;
    }
    const node=document.createElement('span');node.className=token.display?'translation-math display':'translation-math';
    try {
      katex.render(token.text,node,{displayMode:token.display,throwOnError:true,trust:false,strict:'ignore',maxExpand:1000,maxSize:20});
    }catch{
      node.textContent=token.raw;node.classList.add('math-fallback');
    }
    element.append(node);
  }
}
