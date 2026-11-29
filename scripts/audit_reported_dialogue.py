"""Offline word identity audit against the user's corrected transcript. Not an app dependency."""
from collections import Counter
from difflib import SequenceMatcher
import json
import re
import sys
import unicodedata
from scipy.optimize import linear_sum_assignment
import numpy as np


TRUTH = """
J Mulezinha. Porra!
L O que você tá fazendo no carro da minha mãe, hein?
J Não bate muito bem da cabeça, né garota?
L Vai se fuder!
P Ei, ei! Fica parado ai!
J Ai, merda.
P Não se mexam!
L Idiota!
J Ai, a culpa é sua.
L Aí, cara, é teu dia de sorte.
J Ah, cê jura? Abra o bico.
L Na verdade, o carro não é meu. Eu roubei ele.
J Cê roubou? Cê não falou que o carro era da sua mãe?
L Eu roubei pra minha mãe. Fudeu. Relaxa, cara, você não tá em posição de julgar ninguém aqui. Só segue o meu plano e a gente sai dessa merda, tá?
J Fudeu.
L Cala a boca.
P Tudo bem, moça? Conhece esse cara?
L Conheço. É, o meu namorado. É um novo carro. A gente tava brigando pra ver quem ia dirigir.
P Sério? Vamos ter que checar a placa.
L É, ele queria dirigir, mas dirige igual a uma bicha.
J O quê?
L Pior que a minha avó, e ela tem catarata.
P Já chega.
J E você aqui, não vale nada. E é maluca também.
L Não me chama de maluca, irmão.
J Por quê?
P Tá bom, já chega.
J Maluca.
L Repete pra tu ver.
J Aí, tá bom, beleza. Fecha a brincadeira. Mas ela não bate bem, não.
L Nossa, tá fudido. tudo bem aí?
J Tá, tudo bem.
L Vamos sair daqui?
J Bora.
L Eu dirijo.
J Fechou.
"""


def tokens(text):
    return re.findall(r"[a-z0-9]+",unicodedata.normalize("NFKD",text.lower()).encode("ascii","ignore").decode())


def score(cues):
    ref=[(w,line[0]) for line in TRUTH.strip().splitlines() for w in tokens(line[2:])]
    hyp=[(w,c.get("speaker"),round(c["start"],2)) for c in cues for w in tokens(c["text"])]
    pairs=[(ref[i+k],hyp[j+k]) for i,j,n in SequenceMatcher(None,[x[0] for x in ref],[x[0] for x in hyp],autojunk=False).get_matching_blocks() for k in range(n)]
    votes=Counter((a[1],b[1]) for a,b in pairs if b[1] is not None)
    roles,ids=sorted({a for a,b in votes}),sorted({b for a,b in votes})
    r,s=linear_sum_assignment(-np.array([[votes[a,b] for b in ids] for a in roles]))
    mapping={ids[j]:roles[i] for i,j in zip(r,s)}
    errors=[(b[2],b[0],a[1],mapping.get(b[1])) for a,b in pairs if a[1]!=mapping.get(b[1])]
    return dict(reference=len(ref),recognized=len(hyp),aligned=len(pairs),correct=len(pairs)-len(errors),errors=errors)


if __name__=="__main__":
    with open(sys.argv[1],encoding="utf8") as f:
        print(score(json.load(f)))
