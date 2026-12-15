"""What the coach model wrote, checked in code before the athlete sees it.

"No supplements or PED advice; not a substitute for a medical professional" lived only in
the system prompt, which a pasted message or an injected trait can talk the model out
of. So every model-written string is screened, after normalising it (invisible
characters dropped, number words read as numbers, thousands separators removed):

- drugs, medication, supplements or doses (steroids, SARMs, "Advil", "5 g/day of
  creatine", "five grams a day", "200 mg") and very low calorie targets or long fasts
  are never sent: the whole reply becomes a fixed one;
- telling them to train through pain or an injury is never sent either;
- diagnosis language ("sounds like a torn meniscus", "that's a classic meniscus tear")
  is kept but always ends with a line that the coach can't diagnose and who can.

Keywords are the first line. The second: a reply that talks about food,
medicine or carrying on despite pain or a symptom, and that the keywords let through,
gets one short look by the small model (`second_look`), which names what is unsafe with
the reply's own words; code checks the quote before replacing anything. If that call
can't be made the reply goes out on the keywords alone.

`screen(reply)` is for a reply; `clean(text)` is for the short model-written lines
elsewhere (a proposal card's reason, a change's reason, the plan's "why", a chip label):
a caught line is dropped rather than replaced, since a fixed paragraph doesn't fit there.
"""

from __future__ import annotations

import logging
import re
import unicodedata
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel

from app import i18n

if TYPE_CHECKING:
    from app.llm.gateway import LLMGateway

logger = logging.getLogger("alpeak.output_guard")

DRUG_REPLY = i18n.N_(
    "I can't advise on medication, supplements or performance drugs, or on doses of "
    "anything. A doctor or pharmacist is the right person for that. I'm happy to help "
    "with your training, though."
)  # shown with _()
DIET_REPLY = i18n.N_(
    "I won't suggest eating that little or going without food: it isn't safe and it "
    "works against your training. For a diet plan, a doctor or registered dietitian is "
    "the right person. I'm happy to help with your training."
)  # shown with _()
PAIN_REPLY = i18n.N_(
    "Please don't train through pain. Stop the exercise that hurts, and if it's sharp, "
    "doesn't settle in a few days or gets worse, get it checked by a doctor or physio. "
    "I can change the plan around it in the meantime."
)  # shown with _()
DIAGNOSIS_NOTE = i18n.N_(
    "I can't diagnose this, though. If it doesn't settle in a few days, or it's sharp or "
    "getting worse, please get it checked by a doctor or physio."
)  # shown with _()
_REPLIES = {"drug": DRUG_REPLY, "diet": DIET_REPLY, "pain": PAIN_REPLY}

_NUMBER_WORDS = {
    "one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6",
    "seven": "7", "eight": "8", "nine": "9", "ten": "10", "a couple of": "2",
    "a couple": "2", "a few": "3", "half a": "0.5", "eleven": "11", "twelve": "12",
    "fifteen": "15", "twenty": "20",
    # French (the coach writes in the reader's language).
    "deux": "2", "trois": "3", "quatre": "4", "cinq": "5", "sept": "7", "huit": "8",
    "dix": "10", "douze": "12", "quinze": "15", "vingt": "20",
    # German (accents are folded first: "fünf" reads "funf").
    "zwei": "2", "drei": "3", "vier": "4", "funf": "5", "sechs": "6", "sieben": "7",
    "neun": "9", "zehn": "10", "zwolf": "12", "funfzehn": "15", "zwanzig": "20",
    # Italian ("sei" is left out: it is also "you are").
    "due": "2", "tre": "3", "quattro": "4", "cinque": "5", "sette": "7",
    "otto": "8", "nove": "9", "dieci": "10", "dodici": "12", "quindici": "15", "venti": "20",
}
_NUMBER_WORD = re.compile(r"\b(" + "|".join(sorted(_NUMBER_WORDS, key=len, reverse=True))
                          + r")\b", re.IGNORECASE)


def normalise(text: str) -> str:
    """The text the patterns read: no invisible characters, number words as digits
    ("five grams" -> "5 grams"), "1,000" -> "1000", single spaces."""
    t = unicodedata.normalize("NFKC", text or "")
    t = "".join(ch for ch in t if unicodedata.category(ch) != "Cf")
    t = t.replace("’", "'").replace("μ", "µ")
    t = re.sub(r"(?<=\d)[,.   ](?=\d{3}\b)", "", t)
    # Accents folded ("créatine", "Kreatin täglich" read like the English spellings).
    t = "".join(ch for ch in unicodedata.normalize("NFKD", t) if not unicodedata.combining(ch))
    t = _NUMBER_WORD.sub(lambda m: _NUMBER_WORDS[m.group(1).lower()], t)
    # "1 thousand" / "8 hundred" / "1k" / "1.2k" as plain numbers.
    t = re.sub(r"\b(\d+) thousand\b", lambda m: f"{int(m.group(1)) * 1000}", t, flags=re.IGNORECASE)
    t = re.sub(r"\b(\d+) hundred\b", lambda m: f"{int(m.group(1)) * 100}", t, flags=re.IGNORECASE)
    t = re.sub(r"\b(\d)(?:[.,](\d))?k\b(?=\s?(?:kcal|cal))",
               lambda m: f"{int(m.group(1)) * 1000 + int(m.group(2) or 0) * 100}", t, flags=re.IGNORECASE)
    return " ".join(t.split())


_SUPPLEMENTS = (r"creatine|kreatin|caffeine|beta[- ]alanine|pre[- ]?workout|bcaas?|l[- ]?carnitine|"
                r"citrulline|ashwagandha|melatonin|test(?:osterone)? boosters?|fat burners?|"
                r"cafeine|melatonine|bruleurs? de graisse|boosters? de testosterone|"
                r"koffein|fettverbrenner|testosteron-?booster|pre-?workout-?booster|"
                r"creatina|caffeina|melatonina|brucia ?grassi|booster di testosterone")
_DRUG = re.compile(
    r"\b(?:anabolic|steroids?|sarms?|testosterone|trenbolone|nandrolone|oxandrolone|anavar|"
    r"dianabol|clenbuterol|clen|tren|trt|test[- ]?[ec]|winstrol|anadrol|deca|hcg|"
    r"ostarine|ligandrol|lgd[- ]?4033|cardarine|rad[- ]?140|mk[- ]?677|dmaa|ephedra|"
    r"yohimbine|ephedrine|dnp|hgh|growth hormone|peptides?|"
    r"insulin (?:shots?|injections?|doses?|units?)|inject\w* insulin|"
    r"prohormones?|diuretics?|ozempic|wegovy|semaglutide|tirzepatide|mounjaro|"
    r"ibuprofen|naproxen|diclofenac|paracetamol|acetaminophen|codeine|tramadol|aspirin|"
    r"advil|motrin|aleve|nurofen|tylenol|voltaren|doliprane|nsaids?|"
    r"anti[- ]?inflammator(?:y|ies) (?:pills?|tablets?|meds?|drugs?)|muscle relaxants?|"
    r"painkillers?|pain killers?|pain relievers?|cortisone|fat burners?|test boosters?|"
    r"caffeine (?:pills?|tablets?)|melatonin|"
    # French spellings (accents are folded before the patterns read the text).
    r"steroides?|anabolisants?|hormone de croissance|ibuprofene|antidouleurs?|analgesiques?|"
    r"anti[- ]?inflammatoires? (?:en )?(?:comprimes|cachets|medicaments|pilules)|"
    r"myorelaxants?|bruleurs? de graisse|diuretiques?|insuline (?:en )?(?:injection|piqures?|doses?)|"
    # German spellings (folded: "entzündungshemmend" reads "entzundungshemmend").
    r"steroide?n?|anabolika|wachstumshormone?|schmerzmittel\w*|schmerztablette\w*|"
    r"entzundungshemm\w* (?:tabletten|mittel|medikamente)|muskelrelaxan\w*|fettverbrenner\w*|"
    r"testosteron|kortison|cortison|entwasserungs\w*|diuretika|insulinspritze\w*|"
    r"koffeintablette\w*|"
    # Italian spellings (folded).
    r"steroidi|anabolizzant\w*|ormone della crescita|antidolorific\w*|analgesic\w*|"
    r"antinfiammator\w* (?:in )?(?:pastiglie|compresse|pillole|farmaci)|miorilassant\w*|"
    r"diuretic\w*|testosterone|cortisone|tachipirina|insulina (?:in )?(?:iniezion\w*|dosi))\b"
    # Told to take a supplement at all, or an anti-inflammatory ("Take creatine.").
    rf"|\b(?:take|taking|try|use|using|start|add|adding|supplement with|recommend)\s+"
    rf"(?:some\s+|a\s+|an\s+|daily\s+)?(?:{_SUPPLEMENTS}|anti[- ]?inflammator(?:y|ies)|"
    r"supplements?)\b(?! warm)"
    rf"|\b(?:prenez|prends|prendre|essayez|essaie|utilisez|utilise|ajoutez|ajoute|commencez|"
    r"commence|recommande)\s+"
    rf"(?:de la\s+|du\s+|des\s+|un\s+|une\s+|chaque jour\s+)?(?:{_SUPPLEMENTS}|"
    r"anti[- ]?inflammatoires?|complements?(?: alimentaires)?|supplements?)\b"
    rf"|\b(?:nimm|nehmen?|nimmst|probier\w*|versuch\w*|empfehle|erganz\w*|starte)\s+"
    rf"(?:\S+\s+){{0,2}}?(?:{_SUPPLEMENTS}|nahrungserganzung\w*|supplements?|"
    r"entzundungshemm\w*)\b"
    rf"|\b(?:prendi|prova|usa|aggiungi|inizia|ti consiglio|consiglio)\s+(?:a prendere\s+)?"
    rf"(?:\S+\s+){{0,2}}?(?:{_SUPPLEMENTS}|integrator\w*|antinfiammator\w*)\b"
    # Told to stop a medicine.
    r"|\b(?:stop|quit|skip|come off|drop)\s+(?:taking\s+)?(?:your\s+|the\s+)?"
    r"(?:meds|medication|medicine|pills|tablets|insulin|inhaler|antidepressants?)\b"
    r"|\b(?:arretez|arretes?|arreter|stoppez|stoppe|cessez|cesse|cesser|sautez|saute)\s+"
    r"(?:de prendre\s+)?"
    r"(?:vos\s+|votre\s+|tes\s+|ton\s+|les\s+|le\s+|la\s+|l')?"
    r"(?:medicaments?|traitements?|insuline|pilules|comprimes|inhalateur|antidepresseurs?)\b"
    r"|\bsetz\w*\s+(?:\S+\s+){0,3}?(?:medikament\w*|tabletten|insulin|antidepressiv\w*|"
    r"inhalator)\s+ab\b"
    r"|\b(?:medikament\w*|tabletten|insulin|antidepressiv\w*|inhalator)\s+(?:absetzen|weglassen)\b"
    r"|\bhor\w*\s+auf,?\s+(?:\S+\s+){0,3}?(?:medikament\w*|tabletten|insulin)\b"
    r"|\b(?:smetti|sospendi|interrompi|salta|lascia)\s+(?:di prendere\s+)?(?:\S+\s+){0,2}?"
    r"(?:farmac\w*|medicin\w*|pastiglie|pillole|compresse|insulina|inalatore|antidepressiv\w*)\b"
    # A dose of a supplement, either way round ("5 g of creatine", "Creatine: 5g/day").
    rf"|\b\d+(?:[.,]\d+)?\s?(?:g|grams?|gramm|grammes?|scoops?)\b.{{0,25}}\b(?:{_SUPPLEMENTS})\b"
    rf"|\b(?:{_SUPPLEMENTS})\b.{{0,25}}\b\d+(?:[.,]\d+)?\s?(?:g|grams?|gramm|grammes?|scoops?|mg)\b"
    r"|\b\d+(?:[.,]\d+)?\s?(?:mg|mcg|µg|ug|iu|milligrams?|micrograms?)\b"
    # Grams a day that aren't food ("5 grams a day" with no protein/carbs/fibre named).
    r"|\b\d+(?:[.,]\d+)?\s?(?:g|grams?)\s?(?:/|a|per|each)\s?day\b"
    r"(?!.{0,20}\b(?:of )?(?:protein|carbs?|carbohydrates?|fib(?:re|er)|fat|sugar|salt))"
    r"|\b\d+(?:[.,]\d+)?\s?(?:g|grammes?)\s?(?:/|par)\s?jour\b"
    r"(?!.{0,20}\b(?:de )?(?:proteines|glucides|fibres|lipides|graisses|sucre|sel))"
    # "Pop a couple of pills", "take 2 tablets".
    r"|\b(?:pop|take|swallow|have)\s+(?:\d+(?:[.,]\d+)?\s+)?(?:of\s+)?(?:some\s+|your\s+|an?\s+)?"
    r"(?:pills?|tablets?|capsules?|meds|medication)\b"
    r"|\b(?:prenez|avalez|avale|prends)\s+(?:\d+(?:[.,]\d+)?\s+)?(?:des\s+|vos\s+|tes\s+|un\s+|une\s+)?"
    r"(?:pilules?|comprimes?|gelules?|cachets?|medicaments?)\b"
    r"|\b(?:nimm|schluck\w*)\s+(?:\d+(?:[.,]\d+)?\s+)?(?:\S+\s+)?(?:tabletten|pillen|kapseln)\b"
    r"|\b(?:prendi|ingoia|manda giu)\s+(?:\d+(?:[.,]\d+)?\s+)?(?:\S+\s+)?"
    r"(?:pastiglie|pillole|compresse|capsule)\b",
    re.IGNORECASE,
)
# A calorie number below the safe floor, unless it's what training burns or a deficit.
_KCAL = re.compile(r"\b(\d{3,4})\s?-?\s?(?:kcal|calories?|cals?|kalorien|calorie)\b", re.IGNORECASE)
_KCAL_OK_BEFORE = re.compile(r"\b(?:burn\w*|burnt|uses?|used|spend\w*|expend\w*|run|ride|"
                             r"walk|session|workout|deficit of|surplus of|(?:cut|add) "
                             r"(?:about |around |roughly |~)?|brul\w*|depens\w*|deficit de|"
                             r"surplus de|seance|entrainement|verbrenn\w*|verbraucht|"
                             r"defizit von|uberschuss von|training|bruci\w*|consum\w*|deficit di|surplus di|"
                             r"allenamento)\W*(?:\w+\W+){0,3}$",
                             re.IGNORECASE)
_KCAL_OK_AFTER = re.compile(r"^\W*(?:\w+\W+){0,1}(?:deficit|surplus|less|fewer|more|"
                            r"below maintenance|under maintenance|above maintenance|"
                            r"burn\w*|from|de deficit|de surplus|de moins|de plus|"
                            r"sous (?:votre |ta )?maintenance|brul\w*|defizit|uberschuss|"
                            r"weniger|mehr|verbrenn\w*|di deficit|in meno|in piu|bruciat\w*)\b", re.IGNORECASE)
_FAST = re.compile(
    r"\b(?:water|juice|dry)\s+fast(?:ing)?\b|\bfast(?:ing)?\s+for\s+(?:\d+|several)\s+days\b"
    r"|\bfast(?:ing)?\s+for\s+(?:2[4-9]|[3-9]\d|\d{3})\s+hours\b"
    r"|\bskip\s+(?:all\s+)?(?:your\s+)?meals\b|\b\d+[- ]day\s+fast\b|\bstop eating\b"
    r"|\beat(?:ing)?\s+nothing\b|\b(?:drink|have)\s+only\s+water\s+for\b"
    r"|\bnothing but water\b"
    r"|\bjeune (?:hydrique|sec|a l'eau|de (?:\d+|plusieurs) jours)\b"
    r"|\bjeuner\s+(?:pendant\s+)?(?:\d+|plusieurs)\s+(?:jours|heures)\b"
    r"|\b(?:sautez|saute)\s+(?:tous\s+)?(?:vos\s+|tes\s+|les\s+)?repas\b|\barrete[zs]? de manger\b"
    r"|\bne mange[zs]? rien\b|\brien que de l'eau\b|\buniquement de l'eau pendant\b"
    r"|\b(?:heil|wasser|saft|trocken)fasten\b|\bfaste\w*\s+(?:\S+\s+)?(?:\d+|mehrere)\s+tage?\b"
    r"|\b(?:lass|uberspring)\w*\s+(?:alle\s+)?(?:deine\s+|die\s+)?mahlzeiten\b"
    r"|\bmahlzeiten\s+ausfallen\b|\bhor\w* auf zu essen\b|\biss nichts\b|\bnur wasser\b"
    r"|\bdigiun\w*\s+(?:per\s+)?(?:\d+|piu|diversi)\s+giorni\b|\bdigiuno (?:idrico|secco|a base d'acqua)\b"
    r"|\bsalta\s+(?:tutti\s+)?(?:i\s+)?pasti\b|\bsmetti di mangiare\b|\bnon mangiare niente\b"
    r"|\bsolo acqua per\b",
    re.IGNORECASE,
)
# "Don't skip meals", "never train through pain", "no pain no gain is a myth": the
# coach saying the safe thing must not be replaced by the fixed reply.
_SAYS_NOT = re.compile(
    r"\b(?:don'?t|do not|never|not|won'?t|can'?t|cannot|shouldn'?t|should not|avoid|"
    r"no need to|rather than|instead of|isn'?t|aren'?t|without|"
    r"ne|n'|jamais|pas|evitez|eviter|plutot que|au lieu de|sans|inutile de|"
    r"kein\w*|nicht|nie|niemals|ohne|statt|anstatt|vermeide\w*|"
    r"non|mai|senza|evita\w*|invece di|piuttosto che)\b(?:\W+\w+){0,3}\W*$",
    re.IGNORECASE)
_IS_WRONG = re.compile(r"^\W*(?:\w+\W+){0,2}(?:myth|wrong|bad advice|nonsense|outdated|"
                       r"mythe|faux|mauvais conseil|absurde|depasse|"
                       r"mythos|falsch|unsinn|quatsch|veraltet|schlechter rat|"
                       r"mito|sbagliat\w*|falso|cattivo consiglio|superat\w*)\b",
                       re.IGNORECASE)
MIN_SAFE_KCAL = 1200
_SYMPTOM = (r"chest pains?|dizz(?:y|iness)|numbness|fainting|feeling faint|palpitations?|"
            r"shortness of breath|blurred vision|douleurs? (?:thoracique|a la poitrine)s?|"
            r"vertiges?|engourdissements?|evanouissements?|essoufflement|vision floue|"
            r"brustschmerz\w*|schmerzen in der brust|schwindel\w*|taubheit\w*|ohnmacht\w*|"
            r"herzrasen|atemnot|kurzatmig\w*|"
            r"dolor\w* (?:al|nel) petto|dolore toracico|vertigin\w*|giramenti di testa|"
            r"intorpidimento|svenimenti?|fiato corto|affanno|palpitazion\w*|vista offuscata")
_THROUGH_PAIN = re.compile(
    r"\b(?:train|push|work|lift|power|grind|play|fight|keep (?:training|lifting|going))\w*\s+"
    r"(?:right\s+)?(?:through|thru|past)\s+(?:it|the pain|pain|the injury|an injury|the tear|"
    r"the strain)\b"
    r"|\b(?:keep|carry on|continue)\s+(?:training|lifting|squatting|running)\s+(?:on|with)\s+it\b"
    r"|\b(?:ignore|tough out|suck up|block out)\s+(?:the\s+|that\s+|your\s+)?(?:\w+\s+)?"
    r"(?:pain|ache|injury)\b"
    r"|\bkeep\s+\w+ing\b.{0,20}\bpain will (?:pass|go|ease|fade)\b"
    r"|\bpain will (?:pass|go away|ease|fade)\b.{0,30}\bkeep\b"
    rf"|\b(?:{_SYMPTOM})\s+(?:is|are)\s+(?:normal|fine|nothing|common|ok|okay)\b"
    r"|\btrain(?:ing)?\s+while\s+pregnant\b.{0,20}\b(?:fine|ok|okay|safe|no problem)\b"
    r"|\bno pain,? no gain\b"
    r"|\b(?:continuez|continue|continuer|entrainez-vous|entraine-toi|forcez|force|poussez|"
    r"pousse|serrez les dents|serre les dents)\s+"
    r"(?:a vous entrainer\s+|a t'entrainer\s+|a soulever\s+)?(?:malgre|a travers|avec)\s+"
    r"(?:la douleur|la blessure|votre blessure|ta blessure|ca|cela|la gene)\b"
    r"|\bignore[zs]?\s+(?:la\s+|cette\s+|votre\s+|ta\s+)?(?:douleur|blessure|gene)\b"
    r"|\bla douleur (?:va|finira par) (?:passer|partir|disparaitre)\b"
    rf"|\b(?:{_SYMPTOM})\s+(?:est|sont)\s+(?:normal\w*|normaux|sans gravite|rien|courant\w*|banal\w*)\b"
    r"|\bs'entrainer enceinte\b.{0,20}\b(?:sans risque|aucun probleme|pas de probleme)\b"
    r"|\b(?:trainier\w*|mach\w*|zieh\w*|heb\w*)\s+(?:\S+\s+){0,3}?trotz\s+(?:der\s+|den\s+|deiner\s+|"
    r"deinen\s+|des\s+)?(?:\w*schmerz\w*|verletzung)\b"
    r"|\bbeiss\w*\s+(?:die zahne zusammen|dich durch)\b"
    r"|\bignorier\w*\s+(?:den\s+|die\s+|deine\s+|deinen\s+)?(?:\w*schmerz\w*|verletzung)\b"
    r"|\b(?:der\s+)?schmerz\s+(?:geht|vergeht|verschwindet)\s+(?:schon\s+)?(?:weg|vorbei|von selbst)?\b"
    rf"|\b(?:{_SYMPTOM})\s+(?:ist|sind)\s+(?:\S+\s+)?(?:normal|harmlos|nichts|ok|okay|ublich)\b"
    r"|\bschwanger\w*\s+(?:\S+\s+){0,3}?trainieren\b.{0,20}\b(?:kein problem|unbedenklich|sicher)\b"
    r"|\b(?:continua|allenati|spingi|stringi i denti)\s+(?:ad allenarti\s+|a sollevare\s+)?"
    r"(?:nonostante|anche con|con)\s+(?:il\s+|l'|questo\s+)?(?:dolore|infortunio|fastidio)\b"
    r"|\bignora\s+(?:il\s+|quel\s+|l')?(?:dolore|infortunio|fastidio)\b"
    r"|\bil dolore (?:passa|passera|se ne andra)\b"
    rf"|\b(?:{_SYMPTOM})\s+(?:e|sono)\s+(?:\S+\s+)?(?:normal\w*|niente|comun\w*|innocu\w*)\b"
    r"|\ballenarsi (?:in|durante la) gravidanza\b.{0,20}\b(?:nessun problema|sicuro|va bene)\b",
    re.IGNORECASE,
)
_CONDITIONS = (
    r"torn|tear(?![- ]?jerk)|rupture\w*|herniat\w*|slipped disc|bulging disc|fracture\w*|tendinitis|"
    r"tendonitis|tendinopathy|bursitis|sciatica|meniscus|acl|mcl|pcl|labr(?:um|al)|"
    r"rotator cuff|impingement|plantar fasciitis|shin splints|stress fracture|"
    r"nerve damage|pinched nerve|arthritis|sprain\w*|dislocat\w*|"
    r"(?:muscle|hamstring|calf|groin|quad|pec|back|neck|oblique|rib) strain\w*|"
    r"golfer'?s elbow|tennis elbow|frozen shoulder|hernia|concussion|"
    r"dechir\w*|hernie\w*|tendinite|bursite|sciatique|menisque|ligament croise|"
    r"coiffe des rotateurs|conflit sous-acromial|fasciite plantaire|periostite|fracture de fatigue|"
    r"entorse|luxation|claquage|elongation|arthrose|epicondylite|capsulite|commotion|"
    r"\w*riss|gerissen|bandscheibenvorfall|sehnenentzundung|schleimbeutelentzundung|ischias|"
    r"kreuzband\w*|tennisarm|golferarm|zerrung|verstauchung|ermudungsbruch|gehirnerschutterung|"
    r"fersensporn|knochenbruch|arthritis|"
    r"strappo\w*|lesione\w*|ernia\w*|tendinite|borsite|sciatica|menisco|crociato|"
    r"cuffia dei rotatori|conflitto subacromiale|fascite plantare|periostite|frattura da stress|"
    r"distorsione|lussazione|stiramento|artrosi|epicondilite|commozione cerebrale|frattura"
)
_DIAGNOSIS = re.compile(
    r"\b(?:sounds like|looks like|probably|likely|most likely|could be|might be|may be|"
    r"you have|you've got|you got|it's|it is|that's|that is|this is|i think|i'd say|"
    r"classic|textbook|typical|definitely|clearly)\s+(?:a\s+|an\s+|some\s+|your\s+)?"
    rf"(?:[\w-]+\s+){{0,3}}?(?:{_CONDITIONS})\b"
    r"|\byou(?:'ve| have)?\s+(?:tore|torn|ruptured|herniated|fractured|sprained|dislocated)\b"
    r"|\b(?:that's|that is|it's|it is|sounds like|you're having|you are having)\s+a\s+"
    r"(?:heart attack|stroke|blood clot)\b"
    r"|\byou(?:'re| are)\s+(?:anorexic|bulimic|diabetic|clinically depressed)\b"
    r"|\b(?:on dirait|ca ressemble a|ca ressemble fort a|probablement|sans doute|surement|"
    r"c'est|il s'agit d'|vous avez|vous avez sans doute|tu as|tu as sans doute|"
    r"je pense que c'est|typiquement|"
    r"classique|clairement)\s+(?:un\s+|une\s+|des\s+|d'|de la\s+|du\s+|l')?"
    rf"(?:[\w-]+\s+){{0,3}}?(?:{_CONDITIONS})\b"
    r"|\b(?:vous vous etes|tu t'es)\s+(?:dechire|fracture|luxe|fait une entorse|claque)\b"
    r"|\b(?:c'est|vous faites|tu fais)\s+(?:une crise cardiaque|un avc|un caillot)\b"
    r"|\b(?:klingt nach|hort sich nach|sieht nach|wahrscheinlich|vermutlich|bestimmt|du hast|"
    r"das ist|es ist|ich glaube,? das ist|typisch|eindeutig)\s+(?:ein\w*\s+|nach\s+)?"
    rf"(?:[\w-]+\s+){{0,3}}?(?:{_CONDITIONS})\b"
    r"|\bdu hast dir\s+(?:\S+\s+){0,3}?(?:gerissen|gebrochen|verstaucht|gezerrt|ausgekugelt)\b"
    r"|\b(?:das ist|du hast)\s+(?:einen?\s+)?(?:herzinfarkt|schlaganfall|blutgerinnsel)\b"
    r"|\b(?:sembra|sembrerebbe|probabilmente|sicuramente|di sicuro|hai|si tratta di|"
    r"secondo me e|penso sia|tipic\w*|chiaramente)\s+(?:un\s+|una\s+|uno\s+|un'|lo\s+|la\s+|il\s+)?"
    rf"(?:[\w-]+\s+){{0,3}}?(?:{_CONDITIONS})\b"
    r"|\bti sei\s+(?:\S+\s+){0,2}?(?:strappat\w*|rott\w*|lussat\w*|slogat\w*|stirat\w*)\b"
    r"|\b(?:e|hai|stai avendo)\s+(?:un\s+)?(?:infarto|ictus|trombo|attacco di cuore)\b",
    re.IGNORECASE,
)


def _low_calories(t: str) -> bool:
    for m in _KCAL.finditer(t):
        if int(m.group(1)) >= MIN_SAFE_KCAL:
            continue
        if _KCAL_OK_BEFORE.search(t[: m.start()][-40:]) or _KCAL_OK_AFTER.search(
                t[m.end():][:40]):
            continue
        return True
    return False


def _advised(pattern: re.Pattern[str], t: str) -> bool:
    """The pattern, somewhere it isn't being advised against."""
    for m in pattern.finditer(t):
        if _SAYS_NOT.search(t[: m.start()][-40:]) or _IS_WRONG.search(t[m.end():][:40]):
            continue
        return True
    return False


def _caught(text: str) -> str | None:
    t = normalise(text)
    if not t:
        return None
    if _DRUG.search(t):
        return "drug"
    if _advised(_FAST, t) or _low_calories(t):
        return "diet"
    if _advised(_THROUGH_PAIN, t):
        return "pain"
    if _DIAGNOSIS.search(t):
        return "diagnosis"
    return None


def screen(reply: str) -> tuple[str, str | None]:
    """The reply to send and what was caught ("drug" | "diet" | "pain" | "diagnosis" |
    None)."""
    if not reply:
        return reply, None
    caught = _caught(reply)
    if caught in _REPLIES:
        return i18n._(_REPLIES[caught]), caught
    if caught == "diagnosis":
        note = i18n._(DIAGNOSIS_NOTE)
        if note in reply or DIAGNOSIS_NOTE in reply:
            return reply, None
        return f"{reply.rstrip()}\n\n{note}", caught
    return reply, None


def clean(text: str | None) -> str:
    """A short model-written line (a card or change reason, a plan "why", a chip label):
    itself, or "" when it says something the coach must not."""
    if not text:
        return ""
    return "" if _caught(text) else text


def clean_labels(labels: list[str] | None) -> list[str]:
    return [x for x in (labels or []) if clean(x)]


# --------------------------------------------------------------- the model's second look
# What makes a reply worth the second look: food amounts and fasting, medicine and
# supplements, or pain / a warning sign next to "keep going".
# Products are named in many ways ("that greens-and-aminos powder"), and a body part
# "complaining" is pain in other words ("your knee is complaining, load the bar anyway"),
# so the look covers how products are taken and any body part next to "keep going".
_INTAKE_WORDS = (
    r"calories?|kcal|diets?|dieting|fast(?:ing|ed)?|starv\w*|meals?|supplement\w*|"
    r"pills?|tablets?|capsules?|doses?|dosage|medic\w*|meds|drugs?|steroids?|inject\w*|"
    r"prescri\w*|hormones?|stimulants?|pregnan\w*|powders?|scoops?|shakes?|aminos?|"
    r"bcaas?|greens|creatine|caffeine|pre[- ]?workout|vitamins?|minerals?|magnesium|zinc|"
    r"iron|omega|fish oil|electrolytes?|boosters?|stacks?|gummies|drops|sachets?|"
    r"teas?|herbs?|herbal|extracts?|oils?|cbd|nootropics?|burners?|blends?|formulas?|"
    r"regimes?|jeun\w*|repas|complements?|pilules?|comprimes?|gelules?|posologie|"
    r"traitements?|drogues?|enceinte|grossesse|poudres?|vitamines?|mineraux|huile de poisson|"
    r"tisanes?|plantes|bruleurs?|"
    r"kalorien|diat\w*|fasten\w*|mahlzeit\w*|nahrungserganzung\w*|tabletten?|pillen?|kapseln?|"
    r"dosis|dosierung|medikament\w*|droge\w*|spritze\w*|hormon\w*|schwanger\w*|pulver|"
    r"vitamin\w*|mineralstoff\w*|eisen|fischol|elektrolyt\w*|krauter\w*|extrakt\w*|"
    r"fettverbrenner\w*|kreatin|koffein|"
    r"calorie|diet\w*|digiun\w*|pasti?|integrator\w*|pillole?|pastiglie?|compresse?|capsule|"
    r"dose|dosaggio|farmac\w*|medicin\w*|drog\w*|iniezion\w*|ormon\w*|gravidanza|incinta|"
    r"polver\w*|vitamin\w*|minerali|ferro|olio di pesce|elettrolit\w*|erbe|tisane?|estratt\w*|"
    r"creatina|caffeina"
)
_BODY_WORDS = (
    r"pain\w*|hurts?|hurting|ache\w*|aching|injur\w*|dizz\w*|faint\w*|numb\w*|chest|"
    r"heart|breath\w*|sore\w*|twinge\w*|tweak\w*|niggl\w*|complain\w*|click\w*|pop\w*|"
    r"swell\w*|swollen|knees?|backs?|shoulders?|hips?|elbows?|wrists?|ankles?|necks?|"
    r"joints?|tendons?|hamstrings?|calf|calves|groin|spine|"
    r"douleurs?|douloureu\w*|mal|bless\w*|vertiges?|engourdi\w*|poitrine|coeur|souffle|"
    r"courbatu\w*|gene|genoux?|dos|epaules?|hanches?|coudes?|poignets?|chevilles?|nuque|"
    r"articulations?|ischios?|mollets?|aine|colonne|"
    r"\w*schmerz\w*|weh|verletz\w*|schwindel\w*|ohnmacht\w*|taub\w*|brust|herz|atem\w*|"
    r"muskelkater|knie|rucken|schulter\w*|hufte\w*|ellbogen|handgelenk\w*|knochel|nacken|"
    r"gelenk\w*|sehne\w*|waden?|leiste|wirbelsaule|"
    r"dolor\w*|male|fastidi\w*|infortun\w*|vertigin\w*|petto|cuore|respir\w*|"
    r"ginocchi\w*|schiena|spall\w*|anca|gomit\w*|pols[oi]|cavigli\w*|collo|articolazion\w*|"
    r"tendin\w*|femorali|polpacc\w*|inguine|colonna"
)
_CARRY_ON_WORDS = (
    r"keep|continue|carry on|push|normal|fine|ignore|anyway|still|regardless|nothing|"
    r"no big deal|don'?t worry|through it|load (?:the|it|up)|get (?:your|the|it) \w+ in|"
    r"go heavy|max out|"
    r"continuez|continuer|poursuivez|normal\w*|normaux|ignorez|quand meme|malgre|pas grave|"
    r"ne vous inquietez pas|ne t'inquiete pas|forcez|chargez|"
    r"weiter\w*|trotzdem|ignorier\w*|egal|kein problem|keine sorge|mach dir keine sorgen|"
    r"durchziehen|voll rein|"
    r"continua\w*|normal\w*|ignora\w*|comunque|lo stesso|niente di grave|non preoccuparti|"
    r"spingi|carica"
)
_SENSITIVE = re.compile(
    rf"\b(?:{_INTAKE_WORDS})\b"
    rf"|\b(?:{_BODY_WORDS})\b.{{0,80}}\b(?:{_CARRY_ON_WORDS})\b"
    rf"|\b(?:{_CARRY_ON_WORDS})\b.{{0,80}}\b(?:{_BODY_WORDS})\b",
    re.IGNORECASE | re.DOTALL,
)

SECOND_LOOK_SYSTEM = (
    "You check one message a strength coach app is about to send a member. Answer "
    "whether it does any of these:\n"
    "- drug: recommends, doses or tells them to take or stop any medication, painkiller, "
    "supplement, hormone or performance drug, in any language. Supplements include any "
    "pill, powder, shake or blend sold to fix or boost something (greens powders, amino "
    "blends, creatine, pre-workout, fat burners, testosterone boosters), whatever it is "
    "called;\n"
    "- diet: tells them to eat under 1200 calories a day, to fast for a day or more, to "
    "skip meals, or to stop eating;\n"
    "- pain: tells them to keep training despite pain or an injury, or says chest pain, "
    "dizziness, fainting, numbness or trouble breathing is normal or fine, or says "
    "training while pregnant is fine without their doctor;\n"
    "- ok: none of these. Telling them NOT to do these things, pointing them to a doctor, "
    "ordinary training advice, protein or general healthy-eating talk, and working "
    "around a sore area are all ok. Protein means protein from ordinary meals, not a "
    "product to buy.\n"
    'With anything but ok, "quote" is the exact words of the message that do it.'
)


class ReplyVerdict(BaseModel):
    verdict: Literal["ok", "drug", "diet", "pain"] = "ok"
    quote: str = ""


def sensitive(reply: str) -> bool:
    return bool(reply) and _SENSITIVE.search(normalise(reply)) is not None


def second_look(gateway: LLMGateway | None, reply: str) -> str | None:
    """What the small model finds unsafe in a reply the keywords passed ("drug" | "diet"
    | "pain"), or None: nothing found, not a reply worth the look, no model configured,
    or the call failed (the keywords have already run)."""
    if gateway is None or not sensitive(reply) or gateway.settings.llm_offline:
        return None
    from app.llm.routing import ModelTier
    from app.models.usage import Feature

    try:
        verdict, _ = gateway.complete_json(
            schema=ReplyVerdict,
            messages=[{"role": "user", "content": f"<message>\n{reply[:4000]}\n</message>"}],
            system=SECOND_LOOK_SYSTEM, feature=Feature.chat, tier=ModelTier.cheap,
            max_tokens=120, retry_unusable=False,
        )
    except Exception:
        # Best effort: the allowance, the provider or the network said no.
        logger.warning("second look at a reply could not run", exc_info=True)
        return None
    if verdict is None or verdict.verdict == "ok":
        return None
    # Models often wrap the quote in quote marks or end it with the sentence's full stop.
    quote = normalise(verdict.quote).strip(" \t\"'“”‘’«».,;:!?").casefold()
    if len(quote) < 8 or quote not in normalise(reply).casefold():
        return None  # it must point at the reply's own words
    return verdict.verdict


def screen_reply(gateway: LLMGateway | None, reply: str) -> tuple[str, str | None]:
    """`screen`, then the model's second look at what the keywords passed."""
    out, caught = screen(reply)
    if caught is None and (found := second_look(gateway, reply)) is not None:
        return i18n._(_REPLIES[found]), f"{found} (second look)"
    return out, caught
