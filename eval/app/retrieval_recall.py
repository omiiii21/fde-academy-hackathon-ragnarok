from datetime import date
from pathlib import Path
import sys
from time import perf_counter
from rag_index import RagDocumentIndex, _tokenize
from evidence import exclusion_reason, in_window

POL="15_Policy_Wording_Private_Car_v5.pdf"
ADD="03_Addon_Covers_Wording.pdf"
GRV="14_Grievance_Redressal_Policy.pdf"
# Hand-labeled against the published texts, before observing model output.
CASES=[
 ("Will you pay for a dent that was already there the day before my insurance began?",POL,"E6"),
 ("My car was being used as a paid taxi when it crashed. Is that covered?",POL,"E3"),
 ("Does ordinary wear and tear or a mechanical breakdown qualify?",POL,"E5"),
 ("Will my paid repair affect next year's no-claim discount?",POL,"G2"),
 ("Can I take the no-claim bonus with me to a replacement vehicle when I sell this one?",POL,"G3"),
 ("Is cashless repair available at a garage outside your network?",POL,"F4"),
 ("How quickly do you settle an admissible claim once the final required document arrives?",POL,"F5"),
 ("Does the age limit on buying Nil Depreciation apply on the policy start date?",ADD,"N4"),
 ("Do compulsory and voluntary deductibles still apply if I bought Nil Depreciation?",ADD,"N5"),
 ("If the complaint was already resolved but I am unhappy with its resolution, who gets the escalation?",GRV,"R3"),
 ("Does the claims desk tell me whether to take legal action?",GRV,"R4"),
 ("Where can I raise a grievance if I don't want to go through the helpline?",GRV,"R1"),
]
CASES=[(q,s,"clause "+l) for q,s,l in CASES]
ROLE="customer"
V="v5"
AS_OF=date(2026,12,19)
t=perf_counter()
idx=RagDocumentIndex.from_documents(Path(sys.argv[1]))
print(f"index_chunks={len(idx.chunks)} seconds={perf_counter()-t:.3f}")
assert all((src, loc) in {(c.source_id,c.locator) for c in idx.chunks} for _,src,loc in CASES), [(src,loc) for _,src,loc in CASES if (src,loc) not in {(c.source_id,c.locator) for c in idx.chunks}]

def baseline(q):
    qt=set(_tokenize(q,expand_synonyms=False))
    matches=[]
    for c in idx.chunks:
        if exclusion_reason(c,ROLE) is not None: continue
        if c.family=="policy_wording" and c.version!=V: continue
        if c.applies_by=="event_date" and not in_window(c,AS_OF): continue
        ct=set(_tokenize(c.text,expand_synonyms=False))
        o=len(qt&ct)
        if o: matches.append((-(o/len(qt|ct)),c.source_id,c.locator))
    return [(s,l) for _,s,l in sorted(matches)[:5]]

def rank(keys,key):
    return keys.index(key)+1 if key in keys else 0

t=perf_counter()
scores=[]
for q,src,loc in CASES:
    key=(src,loc)
    current=[(h.chunk.source_id,h.chunk.locator) for h in idx.retrieve(q,ROLE,top_k=5,wording_version=V,as_of=AS_OF)]
    b,c=rank(baseline(q),key),rank(current,key)
    scores.append((b,c))
    print(f"{loc:>3} baseline={b} bm25={c} top1={current[:1]} :: {q}")
for j,name in enumerate(("Jaccard","BM25")):
    print(name, "recall@1",sum(r[j]==1 for r in scores), "recall@5",sum(1<=r[j]<=5 for r in scores),"n",len(scores))
print(f"seconds={perf_counter()-t:.3f}")
