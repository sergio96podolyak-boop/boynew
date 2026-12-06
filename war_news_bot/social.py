"""
דיווחי רשת — ערוצי טלגרם ציבוריים (בעיקר בערבית) שבהם מדווחים על שיגורים בזמן אמת,
וזיהוי מקור/יעד השיגור מתוך הטקסט.

Social reports — public Telegram channels where people post launch sightings,
plus launch origin/target extraction from free text (HE / EN / AR).

קריאת ערוץ: דרך תצוגת הרשת הציבורית https://t.me/s/<channel> — בלי חשבון ובלי מפתחות.
עובד רק לערוצים ציבוריים שהפעילו תצוגה מקדימה (רוב ערוצי החדשות).
"""
from __future__ import annotations

import html
import logging
import re
from datetime import datetime, timezone
from typing import List, Optional, Tuple

import requests

from .sources import NewsItem
from .textfix import clean_title

logger = logging.getLogger(__name__)

_UA = "Mozilla/5.0 (compatible; WarNewsBot/1.0)"

# --------------------------------------------------------------------------- #
# זיהוי שפה
# --------------------------------------------------------------------------- #

_AR = re.compile(r"[؀-ۿ]")
_HE = re.compile(r"[֐-׿]")
_CY = re.compile(r"[Ѐ-ӿ]")


_FA = re.compile(r"[پچژگ]|ی|ک")  # אותיות שקיימות בפרסית ולא בערבית


def detect_lang(text: str) -> str:
    """he / en / ar / fa / ru (ru = כל טקסט בקירילית — רוסית או אוקראינית; התרגום מזהה לבד)."""
    counts = {"ar": len(_AR.findall(text)), "he": len(_HE.findall(text)), "ru": len(_CY.findall(text))}
    lang, n = max(counts.items(), key=lambda kv: kv[1])
    if n <= 5:
        return "en"
    if lang == "ar" and len(_FA.findall(text)) >= 3:
        return "fa"
    return lang


# --------------------------------------------------------------------------- #
# מילות מפתח בערבית, רוסית ואוקראינית (נוספות לעברית/אנגלית שב-bot.py)
# --------------------------------------------------------------------------- #

KEYWORDS_AR = [
    r"صاروخ", r"صواريخ", r"إطلاق", r"اطلاق", r"انطلاق", r"رشقة", r"رشقات", r"باليستي",
    r"مسيرة", r"مسيّرة", r"مسيرات", r"طائرة مسيرة", r"صفارات الإنذار", r"صافرات الإنذار",
    r"اعتراض", r"قصف", r"غارة", r"غارات", r"انفجار", r"انفجارات", r"دوي", r"هجوم", r"استهداف",
]
KEYWORDS_FA = [
    r"موشک", r"پهپاد", r"حمله", r"شلیک", r"انفجار", r"پدافند", r"رهگیری", r"بمباران", r"آژیر",
]
KEYWORDS_RU_UA = [
    r"ракет", r"обстрел", r"обстріл", r"удар", r"шахед", r"дрон", r"бпла", r"беспилотн",
    r"безпілотн", r"тревог", r"тривог", r"пво", r"ппо", r"взрыв", r"вибух", r"атак", r"сбит", r"збит",
]

# --------------------------------------------------------------------------- #
# מקור / יעד / תוקף
# --------------------------------------------------------------------------- #

# קוד → (דגל, שם בעברית, שם באנגלית, ביטויים לזיהוי — כולל שמות תואר וערים מרכזיות)
PLACES = {
    "IL": ("🇮🇱", "ישראל", "Israel", [
        r"israel", r"\bidf\b", r"tel aviv", r"eilat", r"haifa", r"jerusalem",
        r"ישראל", r"צה\"?ל", r"תל אביב", r"אילת", r"חיפה", r"באר שבע", r"ירושלים", r"הגליל", r"גוש דן",
        r"إسرائيل", r"اسرائيل", r"الأراضي المحتلة", r"تل أبيب", r"الكيان", r"حيفا", r"إيلات", r"القدس",
        r"الجليل", r"Израил", r"اسرائیل", r"صهیونیست", r"رژیم صهیونی", r"تل‌آویو",
        r"sderot", r"ashkelon", r"ashdod", r"netivot", r"kiryat shmona", r"metula", r"nahariya", r"beersheba", r"dimona",
        r"golan", r"negev", r"שדרות", r"אשקלון", r"אשדוד", r"נתיבות", r"קריית שמונה", r"מטולה", r"נהריה", r"דימונה",
        r"עוטף עזה", r"הנגב", r"רמת הגולן", r"سديروت", r"عسقلان", r"أسدود", r"كريات شمونة", r"المطلة", r"نهاريا", r"ديمونا"]),
    "IR": ("🇮🇷", "איראן", "Iran", [r"iran", r"tehran", r"hormuz", r"qeshm", r"bandar abbas", r"הורמוז", r"هرمز", r"איראן", r"טהרן", r"إيران", r"ايران", r"طهران", r"Иран", r"ایران", r"تهران", r"سپاه",
                                   r"irgc", r"revolutionary guard", r"משמרות המהפכה", r"الحرس الثوري",
                                   r"isfahan", r"esfahan", r"shiraz", r"tabriz", r"natanz", r"fordo", r"bushehr", r"kermanshah",
                                   r"ahvaz", r"mashhad", r"\bqom\b", r"karaj", r"jask", r"chabahar",
                                   r"איספהאן", r"אספהאן", r"שיראז", r"תבריז", r"נתנז", r"פורדו", r"בושהר", r"כרמאנשאה", r"מש[הה]ד",
                                   r"اصفهان", r"أصفهان", r"شيراز", r"تبريز", r"نطنز", r"فوردو", r"بوشهر", r"مشهد", r"شیراز"]),
    "YE": ("🇾🇪", "תימן", "Yemen", [r"yemen", r"houthi", r"ansar allah", r"sanaa", r"hodeidah", r"hudaydah", r"\baden\b", r"marib",
                                    r"\btaiz\b", r"saada", r"bab el-?mandeb", r"bab al-?mandab",
                                    r"תימן", r"חות'?י", r"צנעא", r"חודיידה", r"עדן", r"באב אל-?מנדב",
                                    r"اليمن", r"الحوثي", r"حوثي", r"أنصار الله", r"صنعاء", r"الحديدة", r"عدن", r"مأرب", r"تعز", r"صعدة",
                                    r"باب المندب", r"Йемен"]),
    "LB": ("🇱🇧", "לבנון", "Lebanon", [r"lebanon", r"hezbollah", r"beirut", r"\btyre\b", r"sidon", r"nabatieh", r"dahiy?eh",
                                       r"bekaa", r"bint jbeil", r"לבנון", r"חיזבאללה", r"ביירות", r"צידון", r"נבטייה",
                                       r"הדאחייה", r"בקעת הלבנון", r"לבנון", r"لبنان", r"حزب الله", r"بيروت", r"صيدا", r"النبطية",
                                       r"الضاحية", r"البقاع", r"بنت جبيل", r"Ливан"]),
    "GZ": ("🇵🇸", "עזה", "Gaza", [r"gaza", r"hamas", r"khan yunis", r"khan younis", r"rafah", r"jabalia", r"islamic jihad",
                                 r"עזה", r"חמאס", r"חאן יונס", r"רפיח", r"ג'באליה", r"הג'יהאד האסלאמי",
                                 r"غزة", r"حماس", r"خان يونس", r"رفح", r"جباليا", r"الجهاد الإسلامي", r"Газ[аеы]"]),
    "IQ": ("🇮🇶", "עיראק", "Iraq", [r"iraq", r"baghdad", r"עיראק", r"בגדד", r"العراق", r"بغداد", r"Ирак"]),
    "SY": ("🇸🇾", "סוריה", "Syria", [r"syria", r"damascus", r"aleppo", r"homs", r"latakia", r"סוריה", r"דמשק", r"חומס",
                                     r"לטקיה", r"سوريا", r"سورية", r"دمشق", r"حلب", r"حمص", r"اللاذقية", r"Сири"]),
    "JO": ("🇯🇴", "ירדן", "Jordan", [r"jordan", r"amman", r"ירדן", r"עמאן", r"الأردن", r"عمان"]),
    "EG": ("🇪🇬", "מצרים", "Egypt", [r"egypt", r"cairo", r"מצרים", r"קהיר", r"مصر", r"القاهرة"]),
    # "الرياض" בלי "الرياضة/الرياضي" (ספורט)
    "SA": ("🇸🇦", "סעודיה", "Saudi Arabia", [r"saudi", r"riyadh", r"jeddah", r"jiddah", r"dammam", r"\babha\b", r"jizan",
                                             r"jazan", r"najran", r"khamis mushait", r"aramco", r"ras tanura", r"abqaiq",
                                             r"yanbu", r"סעודי", r"ריאד", r"ג'דה", r"ארמקו", r"السعودي", r"سعودي", r"الرياض(?![ةيا])",
                                             r"الدمام", r"أبها", r"جازان", r"جيزان", r"نجران", r"خميس مشيط", r"أرامكو",
                                             r"رأس تنورة", r"بقيق", r"ينبع", r"عربستان"]),
    "AE": ("🇦🇪", "איחוד האמירויות", "UAE", [r"\buae\b", r"emirates", r"abu dhabi", r"dubai", r"fujairah", r"אמירויות",
                                            r"דובאי", r"אבו דאבי", r"الإمارات", r"دبي", r"أبو ?ظبي", r"الفجيرة"]),
    "QA": ("🇶🇦", "קטאר", "Qatar", [r"qatar", r"doha", r"al[- ]udeid", r"קטאר", r"דוחה", r"قطر", r"الدوحة"]),
    "BH": ("🇧🇭", "בחריין", "Bahrain", [r"bahrain", r"manama", r"בחריין", r"البحرين", r"المنامة", r"بحرین"]),
    "KW": ("🇰🇼", "כווית", "Kuwait", [r"kuwait", r"כווית", r"الكويت", r"کویت"]),
    "TR": ("🇹🇷", "טורקיה", "Turkey", [r"turkey", r"t[üu]rkiye", r"turkish", r"טורקיה", r"تركيا", r"Турци"]),
    "US": ("🇺🇸", "ארה\"ב", "USA", [r"\bu\.?s\.?(?= (?:strikes?|struck|forces|military|navy|army|air|attack|bomb|warplanes|jets|missile|launch))",
                                    r"united states", r"american", r"pentagon", r"ארה\"?ב", r"אמריק",
                                    r"الولايات المتحدة", r"أمريك", r"الأمريكي", r"США", r"американ", r"آمریکا",
                                    r"(?-i:\bUS\b)", r"\bu\.s\.", r"centcom", r"פנטגון", r"البنتاغون", r"واشنطن", r"washington", r"וושינגטון",
                                    r"trump", r"טראמפ", r"ترامب", r"ترامپ", r"carrier strike group"]),
    "RU": ("🇷🇺", "רוסיה", "Russia", [r"russia", r"moscow", r"kremlin", r"belgorod", r"kursk", r"bryansk",
                                     r"רוסי", r"מוסקבה", r"בלגורוד", r"קורסק", r"روسيا", r"روسي", r"موسكو",
                                     r"Росси", r"российск", r"Москв", r"Белгород", r"Курск", r"Брянск",
                                     r"Росі", r"російськ", r"Брянськ", r"Курськ", r"Бєлгород"]),
    "UA": ("🇺🇦", "אוקראינה", "Ukraine", [r"ukrain", r"kyiv", r"kiev", r"kharkiv", r"odesa", r"odessa",
                                         r"lviv", r"dnipro", r"zaporizh", r"אוקראינ", r"קייב", r"חרקוב",
                                         r"אודסה", r"לבוב", r"دنيبرو", r"أوكرانيا", r"أوكراني", r"كييف",
                                         r"Украин", r"Україн", r"Киев", r"Київ", r"Харк[оі]в", r"Одес", r"Льв[оі]в",
                                         r"Днепр", r"Дніпр", r"Запор"]),
    "BY": ("🇧🇾", "בלארוס", "Belarus", [r"belarus", r"minsk", r"בלארוס", r"بيلاروس", r"Беларус", r"Білорус"]),
    "PL": ("🇵🇱", "פולין", "Poland", [r"poland", r"polish", r"פולין", r"بولندا", r"Польш", r"Польщ"]),
    "KP": ("🇰🇵", "צפון קוריאה", "North Korea", [r"north korea", r"pyongyang", r"צפון קוריאה", r"كوريا الشمالية",
                                                 r"КНДР", r"Северн\w* Коре"]),
    "KR": ("🇰🇷", "דרום קוריאה", "South Korea", [r"south korea", r"seoul", r"דרום קוריאה", r"كوريا الجنوبية"]),
    "JP": ("🇯🇵", "יפן", "Japan", [r"japan", r"tokyo", r"יפן", r"اليابان", r"Япони"]),
    "CN": ("🇨🇳", "סין", "China", [r"china", r"chinese", r"beijing", r"סין", r"الصين", r"Кита"]),
    "TW": ("🇹🇼", "טייוואן", "Taiwan", [r"taiwan", r"טייוואן", r"تايوان", r"Тайван"]),
    "IN": ("🇮🇳", "הודו", "India", [r"\bindia", r"new delhi", r"הודו", r"الهند"]),
    "PK": ("🇵🇰", "פקיסטן", "Pakistan", [r"pakistan", r"פקיסטן", r"باكستان"]),
    "SD": ("🇸🇩", "סודן", "Sudan", [r"sudan", r"khartoum", r"סודן", r"السودان", r"الخرطوم"]),
}
_PAT = {code: "|".join(v[3]) for code, v in PLACES.items()}

# שיגור: "מ־X" / "לעבר Y". {p} = ביטויי המקום.
_LAUNCH_EN = r"(?:launch\w*|fire[sd]?|firing|missiles?|rockets?|drones?|uavs?|projectiles?|barrages?|salvos?)"
_LAUNCH_HE = r"(?:שיגור\S*|שוגר\S*|שיגר\S*|ירי|נור\S*|טיל\S*|רקט\S*|כטב\"?ם\S*|כטב\"?מים|רחפנ\S*|מל\"?ט\S*|מזל\"?ט\S*)"
_WEAPON_EN = r"(?:missiles?|rockets?|drones?|uavs?|projectiles?|barrages?|salvos?|ballistic|cruise|interceptors?|mortars?)"
_FROM = [r"\b" + _LAUNCH_EN + r"\s+(?:\S+\s+){{0,6}}?from (?:the )?(?:{p})",
         # "Iran launches missiles" / "Hezbollah fires rockets" — רק עם נשק ("Ukraine launches operations" זה לא שיגור)
         r"(?:{p})[^\s:]*\s+(?:\S+\s+){{0,1}}?(?:launch\w*|fire[sd]?|firing)\s+(?:\S+\s+){{0,3}}?" + _WEAPON_EN,
         # "drone launched by the Houthis"
         r"(?:launch\w*|fired)\s+by\s+(?:the\s+)?(?:\S+\s+){{0,2}}?(?:{p})",
         # "Houthi drone headed towards Riyadh" / "Iranian missiles hit Haifa"
         r"(?:{p})[^\s:]*\s+(?:ballistic\s+|cruise\s+|kamikaze\s+|suicide\s+|attack\s+)?(?:drones?|missiles?|rockets?|uavs?)\s+"
         r"(?:\S+\s+){{0,2}}?(?:headed|heading|aimed|launched|fired|targeting|targeted|toward|towards|hit|hits|struck|"
         r"slam\w*|rain\w*|land\w*|fell|falls?|crash\w*|impact\w*)\b",
         _LAUNCH_HE + r"\s+(?:\S+\s+){{0,5}}?מ(?:{p})",
         r"(?:إطلاق|اطلاق|انطلاق|أطلق\S*|اطلق\S*|صواريخ|صاروخ|مسيرات?|مسيّرات?|رشقة|قذائف)\s+(?:\S+\s+){{0,4}}?من (?:{p})",
         r"انطلاق[^.\n]{{0,25}}(?:{p})",
         # "أطلقها الحوثيون" (שיגרו החות'ים) — לא "أطلق سراح" (שחרר)
         r"(?:أطلق|اطلق)\S*\s+(?:\S+\s+){{0,1}}?(?:{p})(?!\S*\s+سراح)",
         # "مسيرة حوثية" / "صواريخ إيرانية" / "هجمات حوثية"
         r"(?:صاروخ|صواريخ|مسي[ّ]?رة|مسي[ّ]?رات|طائرة بدون طيار|طائرات بدون طيار|هجمات|هجوم|رشقة|قذائف)\S*\s+(?:{p})",
         r"(?:ракет\S*|дрон\S*|БпЛА|шахед\S*|балісти\S*|баллисти\S*|запуск\S*|пуск\S*|летить|летит|курсом)\s+(?:\S+\s+){{0,5}}?(?:из|з|со) (?:{p})",
         r"(?:{p})\S*\s+(?:\S+\s+){{0,3}}?(?:שיגר|שיגרה|שיגרו|ירה|ירתה|ירו)\b", r"שוגר\S*\s+(?:\S+\s+){{0,3}}?מ(?:{p})",
         r"(?:موشک|پهپاد|شلیک|پرتاب)\S*\s+(?:\S+\s+){{0,5}}?از (?:{p})", r"(?:{p})\S*\s+(?:\S+\s+){{0,6}}?شلیک"]
_TO = [r"\b(?:toward|towards|at|on|into|over|against|targeting|targeted|aimed at|"
       r"head(?:ed|ing) (?:for|to|toward|towards)) (?:the )?(?:{p})",
       r"(?:לעבר|לכיוון|אל|על)\s?(?:אזור |העיר |שטח )?(?:{p})",
       r"(?:نحو|باتجاه|على|إلى|الى|في) (?:منطقة |مدينة |محافظة |العاصمة |أجواء |سماء |مطار |قاعدة )?(?:{p})",
       r"(?:по|на|в|над) (?:{p})", r"(?:به سمت|به سوی|علیه) (?:{p})"]

# תקיפה: "X תקף את Y" / "Israeli strikes on Lebanon" / "غارات إسرائيلية على لبنان"
_STRIKE_VERB = (r"(?:strikes?|struck|attack(?:s|ed)?|bomb(?:s|ed|ing)?|hits?|shell(?:s|ed|ing)?|"
                r"pounds?|raids?|airstrikes?|drones? (?:hit|attack|strike)|missiles? (?:hit|strike))")
_STRIKE = [
    r"(?:{a})\w*\s+(?:\w+\s+){{0,3}}?" + _STRIKE_VERB + r"\s+(?:\w+\s+){{0,4}}?(?:in |on |at |against )?(?:the )?(?:{t})(?![\w-]*-backed)",
    r"(?:{a})\w*\s+(?:תקף|תקפה|תקפו|הפציץ|הפציצה|הפציצו|תוקף|תוקפת|תוקפים)\s+(?:\S+\s+){{0,4}}?(?:את |ב|ב־|ב-)?(?:{t})",
    r"(?:תקיפ\w*|הפצצ\w*)\s+(?:\S+\s+){{0,2}}?(?:של |)(?:{a})\w*\s+(?:\S+\s+){{0,3}}?(?:ב|על |ב־|ב-)(?:{t})",
    r"(?:غارة|غارات|قصف|هجوم|ضربة|ضربات)\s+(?:\S+\s+){{0,1}}?(?:{a})\S*\s+(?:\S+\s+){{0,2}}?(?:على|في|ضد) (?:\S+\s+){{0,2}}?(?:{t})",
    r"(?:{a})[^\s:]*\s+(?:\S+\s+){{0,4}}?(?:удар|атак|обстрел|обстріл)\S*\s+(?:\S+\s+){{0,3}}?(?:по|на|в) (?:\S+\s+){{0,1}}?(?:{t})",
    # "الحوثيون يتبنون قصف برج في الرياض" / "حزب الله يستهدف موقعا إسرائيليا"
    r"(?:{a})[^\s:]*\s+(?:\S+\s+){{0,2}}?(?:قصف|استهداف|مهاجمة|ضرب|يستهدف|تستهدف|استهدف\S*|يقصف|تقصف|قصفت|هاجم\S*|يهاجم|"
    r"تهاجم|يضرب|تضرب)\s+(?:(?!\S*(?:غار|صاروخ|صواريخ|طائر|مسي|قصف))\S+\s+){{0,3}}?(?:{t})",
]

# צבא / ארגון שמודיע על תקיפה: "IDF confirms X killed in Gaza airstrike" → ישראל תקפה בעזה
# (רק גופים חמושים — "Gaza health ministry says 20 killed in Israeli strikes" לא יתפרש הפוך)
_ARMY = {
    "IL": r"\bidf\b|israeli (?:army|military|air force|forces|navy)|israel defen[cs]e forces|צה\"?ל|חיל האוויר|"
          r"הצבא הישראלי|الجيش الإسرائيلي|جيش الاحتلال",
    "US": r"centcom|u\.?s\.? (?:military|forces|army|navy|central command)|pentagon|הפנטגון|פיקוד המרכז|"
          r"القيادة المركزية|البنتاغون",
    "RU": r"russian (?:military|army|defen[cs]e ministry|forces)|минобороны|міноборони рф|الدفاع الروسية",
    "UA": r"ukrainian (?:military|army|forces|air force|navy)|\bзсу\b|сили оборони|генштаб",
    "IR": r"\birgc\b|revolutionary guards?|משמרות המהפכה|الحرس الثوري|سپاه",
    "YE": r"houthis?|ansar allah|החות'?ים|الحوثيون|أنصار الله|القوات المسلحة اليمنية",
    "LB": r"hezbollah|חיזבאללה|حزب الله",
    "SA": r"saudi-led coalition|saudi air defen[cs]es?|הקואליציה בהובלת סעודיה|التحالف العربي|تحالف دعم الشرعية|"
          r"التحالف بقيادة السعودية",
}
_CLAIM = [
    r"(?:{army})\S*\s+(?:\S+\s+){{0,1}}?(?:confirms?|confirmed|says?|said|announces?|announced|claims?|claimed|reports?|reported)"
    r"\s+(?:it\s+)?(?:\S+\s+){{0,10}}?(?:killed|eliminated|struck|hit|targeted|destroyed|attacked|bombed)\s+(?:\S+\s+){{0,3}}?"
    r"(?:in |on |at |near )?(?:the )?(?:{t})(?!(?:i|n|an|ian|ese|ish)\b)",
    r"(?:{army})\S*:?\s+(?:\S+\s+){{0,1}}?(?:מאשר|אישר|מודיע|הודיע|מסר|טוען|טען|מדווח|דיווח)\S*:?\s+(?:\S+\s+){{0,10}}?"
    r"(?:חוסל|חוסלו|נהרג|נהרגו|הותקף|הותקפו|הותקפה|תקף|תקפו|תקפנו|חיסל|חיסלנו|הושמד|הושמדו)\S*\s+(?:\S+\s+){{0,3}}?"
    r"(?:ב|על |ב־|ב-)?(?:{t})",
]


def _match(text: str, templates: List[str], exclude: Optional[str] = None) -> Optional[str]:
    """המקום שההתאמה שלו מתחילה הכי מוקדם (בשוויון — הקצרה: "انطلاق صواريخ من لبنان نحو إسرائيل" → לבנון)."""
    best: Tuple[int, int, Optional[str]] = (10 ** 9, 10 ** 9, None)
    for code, p in _PAT.items():
        if code == exclude:
            continue
        for t in templates:
            m = re.search(t.format(p=p), text, re.IGNORECASE)
            if m and (m.start(), m.end()) < best[:2]:
                best = (m.start(), m.end(), code)
    return best[2]


def _match_strike(text: str) -> Tuple[Optional[str], Optional[str]]:
    best: Tuple[int, int, Optional[str], Optional[str]] = (10 ** 9, 10 ** 9, None, None)
    for a, pa in _PAT.items():
        if not re.search(pa, text, re.IGNORECASE):
            continue
        for t, pt in _PAT.items():
            if a == t or not re.search(pt, text, re.IGNORECASE):
                continue
            for tpl in _STRIKE:
                m = re.search(tpl.format(a=pa, t=pt), text, re.IGNORECASE)
                if m and (m.start(), m.end()) < best[:2]:
                    best = (m.start(), m.end(), a, t)
            if a in _ARMY:
                for tpl in _CLAIM:
                    m = re.search(tpl.format(army=_ARMY[a], t=pt), text, re.IGNORECASE)
                    if m and (m.start(), m.end()) < best[:2]:
                        best = (m.start(), m.end(), a, t)
    return best[2], best[3]


# הסלמה / מתיחות (איומים, נקמה, תזוזות כוחות) — בין ארה"ב, איראן וישראל (ומעורבים נוספים)
ESCALATION = re.compile("|".join([
    r"escalat", r"retaliat", r"revenge", r"vows? (?:to )?(?:respond|retaliate|revenge)", r"\bthreat(?:en|ens|ened)?\b",
    r"\bwarn(?:s|ed|ing)?\b", r"\bvow", r"aggression", r"consequences", r"ultimatum", r"high alert", r"mobiliz", r"\bdeploy", r"aircraft carrier",
    r"carrier strike group", r"\bb-2\b", r"bombers?", r"war (?:with|against|on)", r"all-out war", r"nuclear (?:site|facilit|program|deal)",
    r"enrichment", r"ceasefire", r"seiz(?:e|ed|ure) (?:of )?(?:a |an )?(?:tanker|ship|vessel)",
    r"הסלמה", r"נקמה", r"איום", r"איים", r"מאיים", r"כוננות", r"נושאת מטוסים", r"מפציצ", r"גרעין", r"מלחמה (?:עם|נגד|מול|כוללת)", r"הפסקת אש",
    r"תגובה (?:קשה|כואבת|חריפה|צבאית|למתקפה)", r"אולטימטום", r"תוגבר", r"פריסת",
    r"تصعيد", r"انتقام", r"تهديد", r"يهدد", r"توعد", r"حاملة طائرات", r"قاذفات", r"النووي", r"حرب (?:على|ضد|مع|شاملة)", r"استنفار",
    r"وقف إطلاق النار", r"الرد (?:على|العسكري|القاسي)",
    r"تهدید", r"انتقام", r"خونخواهی", r"جنگ (?:با|علیه)", r"هسته‌ای", r"ناو هواپیمابر", r"پاسخ (?:قاطع|سخت|کوبنده|نظامی)",
    r"эскалац", r"угрож", r"ядерн", r"войн[аеуы] с",
]), re.IGNORECASE)
TENSION_PARTIES = ("US", "IR", "IL")
MIDEAST_LAUNCHERS = {"IR", "YE", "LB", "GZ", "IQ", "SY"}

# דיווחי תושבים / עדי ראייה: שמעו מטוסים, פיצוצים, בומים, יירוטים, ראו שובלים בשמיים
EYEWITNESS = re.compile("|".join([
    r"(?:heard|hearing|hear) (?:\S+ ){0,3}(?:jets?|planes?|aircraft|explosions?|blasts?|booms?|bangs?|sirens?|intercept)",
    r"(?:explosions?|blasts?|booms?|loud bangs?|sonic boom|jets?|fighter jets|warplanes|drones?) (?:\S+ ){0,2}(?:heard|seen|spotted|reported) (?:over|in|across|near)",
    r"sound of (?:jets|planes|explosions|interceptions)",
    r"(?:explosions?|blasts?) (?:rock|rocked|rocks|shake|shook|were heard|heard|reported|hit|hits)\b",
    r"פיצוצ\S* (?:\S+ ){0,2}(?:נשמע|הורגש|דווח)", r"דיווחים על פיצוצ", r"פיצוצים (?:עזים |חזקים )?ב",
    r"انفجارات (?:تهز|في|قوية)", r"(?:взрывы|вибухи) (?:в|у|прогремели|пролунали)",
    r"low[- ]flying (?:jets|aircraft|planes)", r"(?:trails?|streaks?) (?:seen|spotted) (?:in|over) the sky",
    r"נשמע(?:ו|ה)? (?:\S+ ){0,2}(?:פיצוצ|בומ|רעש|קולות|מטוס|יירוט|אזעק)", r"רעש(?:י)? (?:של )?מטוסים", r"קולות (?:נפץ|פיצוץ|יירוט)",
    r"מטוסי קרב (?:בשמי|מעל)", r"שובל(?:ים)? בשמיים",
    r"(?:سماع|سمع|تسمع) (?:\S+ ){0,2}(?:دوي|انفجار|أصوات|صوت|طيران)", r"أصوات انفجارات", r"تحليق (?:مكثف|منخفض|للطيران|طيران)",
    r"دوي انفجار", r"رصد (?:صواريخ|مسيرات) في السماء",
    r"صدای (?:انفجار|جنگنده|پدافند)", r"(?:شنیده|شنیده‌شدن) (?:\S+ ){0,2}(?:انفجار|صدا)", r"پرواز (?:جنگنده|هواپیما)",
    r"слышн\w* (?:\S+ ){0,2}(?:взрыв|звук|самолет|пво)", r"звуки (?:взрывов|самолетов|пво)", r"чути (?:\S+ ){0,2}вибух",
]), re.IGNORECASE)
# "תושבים מדווחים" / "עדי ראייה" — נחשב דיווח תושבים רק אם יש גם פיצוץ/מטוס/יירוט
EYEWITNESS_SOFT = re.compile(
    r"residents (?:report|reported|say|hear)|eyewitness|תושבים (?:מדווחים|דיווחו|מספרים)|עדי ראייה|"
    r"شهود عيان|مواطنون (?:يفيدون|أفادوا)|شاهدان عینی|очевидц", re.IGNORECASE)
_SOUND = re.compile(
    r"פיצוצ|בומ|רעש|יירוט|מטוס|explos|blast|boom|jets?\b|intercept|drone|انفجار|دوي|طيران|взрыв|вибух|جنگنده",
    re.IGNORECASE)


def first_place(text: str) -> Optional[str]:
    """המקום הראשון שמוזכר בטקסט (לדיווחי תושבים: איפה שמעו/ראו)."""
    best = (10 ** 9, None)
    for code, pat in _PAT.items():
        m = re.search(pat, text, re.IGNORECASE)
        if m and m.start() < best[0]:
            best = (m.start(), code)
    return best[1]


def is_eyewitness(text: str) -> bool:
    return bool(EYEWITNESS.search(text) or (EYEWITNESS_SOFT.search(text) and _SOUND.search(text)))


def _parties(text: str) -> List[str]:
    """המעורבים מתוך ארה\"ב/איראן/ישראל לפי סדר ההופעה בטקסט."""
    found = []
    for code in TENSION_PARTIES:
        m = re.search(_PAT[code], text, re.IGNORECASE)
        if m:
            found.append((m.start(), code))
    return [c for _, c in sorted(found)]


def is_escalation(text: str) -> bool:
    return bool(ESCALATION.search(text)) and len(_parties(text)) >= 2


# "أطلق سراح" = שחרר, "وقف إطلاق النار" = הפסקת אש — לא שיגור
_NOT_LAUNCH = re.compile(r"(?:أطلق|اطلق|إطلاق|اطلاق)\S*\s+(?:\S+\s+){0,2}?سراح|وقف (?:إطلاق|اطلاق) النار")
_WEAPON_ANY = re.compile(
    r"missile|rocket|drone|\buav|ballistic|טיל|רקט|כטב\"?ם|כטב\"?מ|רחפן|صاروخ|صواريخ|مسي[ّ]?رة|مسي[ّ]?رات|"
    r"بدون طيار|موشک|پهپاد|ракет|дрон|шахед|бпла", re.IGNORECASE)


def detect_event(text: str) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """
    מחזיר (סוג, מקור/תוקף, יעד): סוג = "launch" (שיגור) / "strike" (תקיפה) /
    "tension" (הסלמה בין ארה"ב/איראן/ישראל) / None.
    מבוסס על הטקסט בלבד — "לפי הדיווח".
    """
    text = _NOT_LAUNCH.sub(" ", text)
    attacker, victim = _match_strike(text)
    origin = _match(text, _FROM)
    if attacker and (not origin or origin == attacker):
        if attacker in MIDEAST_LAUNCHERS and _WEAPON_ANY.search(text):
            return "launch", attacker, victim  # "Iranian missiles hit Haifa" — שיגור (עם מפה), לא "תקיפה"
        return "strike", attacker, victim
    if origin:
        target = _match(text, _TO, exclude=origin)  # "أطلقها الحوثيون في اليمن باتجاه الرياض" → היעד: סעודיה
        if not target and origin in MIDEAST_LAUNCHERS and re.search(_PAT["IL"], text, re.IGNORECASE):
            # שיגור מאיראן/תימן/לבנון/עזה/עיראק/סוריה בלי יעד מפורש — אם ישראל מוזכרת, היא כנראה היעד
            target = "IL"
        if origin == "IL" and not target:
            return None, None, None  # "ישראל ... ירי" בלי יעד — לרוב לא שיגור (נסיגה, ירי כוחות וכו')
        return "launch", origin, target
    if is_escalation(text):
        p = _parties(text)
        return "tension", p[0], p[1]
    if is_eyewitness(text):
        return "witness", first_place(text), None
    return None, None, None


def detect_route(text: str) -> Tuple[Optional[str], Optional[str]]:
    """(מקור/תוקף, יעד) — לתאימות לאחור."""
    _, a, b = detect_event(text)
    return a, b


def route_line(kind: Optional[str], origin: Optional[str], target: Optional[str]) -> Tuple[str, str]:
    """שורת מסלול בעברית ובאנגלית, או מחרוזות ריקות."""
    if not kind or not origin:
        return "", ""
    fo, ho, eo, _ = PLACES[origin]
    if kind == "witness":
        f, h, en, _ = PLACES[origin]
        return f"👂 דיווחים מהשטח: {f} {h}", f"👂 Reports from the ground: {f} {en}"
    if kind == "tension":
        ft, ht, et, _ = PLACES[target]
        return (f"⚔️ הסלמה: {fo} {ho}  ·  {ft} {ht}", f"⚔️ Escalation: {fo} {eo}  ·  {ft} {et}")
    if kind == "strike":
        he, en = f"🎯 תוקף לפי הדיווח: {fo} {ho}", f"🎯 Reported attacker: {fo} {eo}"
    else:
        he, en = f"📍 מקור לפי הדיווח: {fo} {ho}", f"📍 Reported origin: {fo} {eo}"
    if target:
        ft, ht, et, _ = PLACES[target]
        he += f"  ←  יעד: {ft} {ht}"
        en += f"  →  target: {ft} {et}"
    return he, en



# --------------------------------------------------------------------------- #
# ערוצי ברירת מחדל (נמצאו בחיפוש — מומלץ לבדוק שהם פעילים; אפשר להחליף ב-NEWS_TG_CHANNELS)
# --------------------------------------------------------------------------- #

# (ערוץ, תיאור, מהימן?) — "מהימן" = מספיק ערוץ אחד כדי לפרסם (לא צריך אימות מערוץ נוסף)
DEFAULT_CHANNELS = [
    # --- ישראל / המזרח התיכון (עברית/אנגלית) ---
    ("abualiexpress", "אבו עלי אקספרס — הזירה הערבית בעברית", True),
    ("manniefabian", "עמנואל פביאן (Times of Israel) — שיגורים לפני האזעקות", True),
    ("ILRedAlertNews", "ILRedAlert News — שיגורים, פיצוצים, התרעות מוקדמות", False),
    ("ramreports", "מבזקי רעם — מבזקים בזמן אמת", False),
    ("amitsegal", "עמית סגל — חדשות ופוליטיקה", False),
    ("OSINTdefender", "OSINTdefender — OSINT עולמי", False),
    ("osint613", "OSINT613 — המזרח התיכון", False),
    # --- ערבית ---
    ("almayadeen", "الميادين — חדשות עאג'ל (לבנון/תימן)", False),
    ("ajanews", "الجزيرة — מבזקי אל-ג'זירה", False),
    ("alyemenchannel", "قناة اليمن الفضائية — תימן", False),
    ("Alyemennet", "اليمن نت — תימן, לבנון, איראן", False),
    ("newsyemn", "أخبار اليمن العاجلة — תימן/לבנון/עזה/איראן", False),
    ("alarabiya", "العربية — מבזקים", False),
    ("AlHadath", "الحدث — מבזקים", False),
    ("asharqnews", "الشرق — חדשות", False),
    ("arabi21news", "عربي21 — חדשות", False),
    ("france24_ar", "فرانس 24 — ערבית", False),
    ("MTVLebanonNews", "MTV Lebanon — לבנון", False),
    ("alakhbar_news", "الأخبار — לבנון", False),
    ("qudsn", "شبكة قدس — עזה והגדה", False),
    # --- איראן (פרסית/אנגלית) — כולל כלי תקשורת ממשלתיים ---
    ("iranintltv", "איראן אינטרנשיונל — אופוזיציה, פרסית", False),
    ("iranintl_en", "Iran International English", False),
    ("presstv", "PressTV — שופר המשטר, אנגלית", False),
    ("FarsNewsInt", "פארס — סוכנות ממשלתית (משמרות המהפכה)", False),
    ("farsna", "פארס — פרסית", False),
    ("irna_1313", "אירנ\"א — סוכנות הידיעות הרשמית", False),
    ("mehrnews", "מהר — סוכנות ממשלתית", False),
    ("iribnews", "IRIB — השידור הממלכתי", False),
    # --- ישראל / ארה"ב / איראן — הסלמה, טילים, מטוסים, תקיפות ---
    ("idfofficial", "דובר צה\"ל — ערוץ רשמי", True),
    ("FlightRadarIL", "מעקב מטוסים — פעילות מטוסי קרב ותדלוק בשמי האזור", True),
    ("N12chat", "חדשות 12 — מבזקים", False),
    ("i24NEWS_HE", "i24NEWS — מבזקים בעברית", False),
    ("israelhayomheb", "ישראל היום — מבזקים", False),
    ("lelotsenzura", "ללא צנזורה — מבזקים", False),
    ("Middle_East_Spectator", "Middle East Spectator — OSINT מהמזרח התיכון", False),
    ("MilitaryNewsEN", "Military News — מבזקים צבאיים", False),
    ("warfareanalysis", "Warfare Analysis — מבזקים", False),
    ("QudsNen", "Quds News Network — עזה והגדה, אנגלית", False),
    # --- OSINT עולמי ---
    ("clashreport", "Clash Report — מבזקי עימותים", False),
    ("warmonitors", "War Monitors — מבזקים", False),
    # --- אוקראינה ---
    ("kpszsu", "חיל האוויר של אוקראינה — רשמי", True),
    ("war_monitor", "War Monitor — ניטור טילים ורחפנים בזמן אמת", True),
    ("UkraineNow", "Ukraine NOW — ערוץ חדשות", False),
    ("suspilnenews", "Суспільне — השידור הציבורי האוקראיני", False),
    ("uniannet", "УНИАН — סוכנות ידיעות", False),
    ("noel_reports", "NOELREPORTS — עדכוני המלחמה", False),
    # --- רוסיה ---
    ("tass_agency", "ТАСС — סוכנות הידיעות הרשמית", False),
    ("rian_ru", "РИА Новости — סוכנות ידיעות רשמית", False),
    ("bbbreaking", "Раньше всех — מבזקים", False),
    ("milinfolive", "Военный осведомитель — בלוגר צבאי", False),
    ("astrapress", "ASTRA — עיתונות עצמאית", False),
    ("meduzalive", "Медуза — עיתונות עצמאית", False),
]

# ערוצים שמדווחים כמעט תמיד על אותו כיוון — משמש כשהטקסט לא מציין מקור (או מציין רק אזור בתוך המדינה)
CHANNEL_HINTS = {
    c: ("launch", "RU", "UA")
    for c in ("kpszsu", "war_monitor")  # ערוצי ניטור בלבד, לא ערוצי חדשות כלליים
}
MONITORING_CHANNELS = set(CHANNEL_HINTS)
# מערוצי הניטור האוקראיניים מפרסמים רק אירוע משמעותי (טילים בליסטיים/שיוט, מתקפה מסיבית, פיצוצים),
# לא כל כטב"ם בודד ש"עובר ליד עיר X" — אחרת הערוץ מוצף
UA_SIGNIFICANT = re.compile(
    r"балісти|баллисти|крилат|ракет|кинджал|кинжал|іскандер|искандер|калібр|калибр|х-101|х-555|х-22|циркон|"
    r"масован|массирован|комбінован|комбинирован|вибух|взрыв", re.IGNORECASE)

# ערוצים רשמיים — מסומנים "הודעה רשמית" ולא "לא מאומת"
OFFICIAL_CHANNELS = {"idfofficial": 'דובר צה"ל', "kpszsu": "חיל האוויר האוקראיני"}


def channel_display_name(channel: str) -> str:
    """שם קריא לערוץ: "אבו עלי אקספרס (טלגרם)" במקום "טלגרם @abualiexpress"."""
    for c, desc, _ in DEFAULT_CHANNELS:
        if c.lower() == (channel or "").lower():
            return desc.split(" — ")[0].strip() + " (טלגרם)"
    return f"טלגרם @{channel}"
# הכיוון רוסיה ← אוקראינה מוחל רק על פוסט שמדבר על איום אווירי
_HINT_CUES = re.compile(r"бпла|дрон|шахед|герань|ракет|балісти|баллисти|крилат|кр\b|тривог|тревог|вибух|взрыв", re.I)

def apply_hint(channel: str, kind, origin, target, text: str = ""):
    """מתקן מסלול לפי ערוץ המקור (למשל: ערוצי ניטור אוקראיניים → רוסיה ← אוקראינה)."""
    hint = CHANNEL_HINTS.get((channel or "").lower()) or CHANNEL_HINTS.get(channel or "")
    if hint and (origin is None or origin == hint[2]) and _HINT_CUES.search(text or ""):
        return hint
    return kind, origin, target


# --------------------------------------------------------------------------- #
# קריאת ערוץ טלגרם ציבורי
# --------------------------------------------------------------------------- #

_POST = re.compile(r'data-post="([\w]+/\d+)"(.*?)(?=data-post="|\Z)', re.S)
_TEXT = re.compile(r'<div class="tgme_widget_message_text[^"]*"[^>]*>(.*?)</div>', re.S)
_TIME = re.compile(r'<time[^>]*datetime="([^"]+)"')


def _html_to_text(s: str) -> str:
    s = re.sub(r"<br\s*/?>", "\n", s)
    s = re.sub(r"<[^>]+>", "", s)
    s = html.unescape(s)
    return re.sub(r"[ \t]+", " ", s).strip()


_FOOTER = re.compile(
    r"t\.me/|https?://|^[@#][\w_]+|הצטרפו|הצטרף|להצטרפות|לערוץ|subscribe|join (?:us|our|the channel)|follow us|"
    r"اشترك|انضم|تابعونا|تابعوا|Подпис|подпис|Присоедин|عضویت|بپیوندید|ـــ|"
    r"whatsapp|viber|instagram|facebook|youtube|tiktok|twitter|ווטסאפ|וואטסאפ|ויבר|Мы в |Ми в |Мы на |Ми на |"
    r"أنا\s|تابع|قناتنا|کانال ما|@\w+\s*$",
    re.IGNORECASE,
)


def _strip_footer(text: str) -> str:
    """מסיר שורות קידום ערוץ / קישורים / האשטגים שערוצים מוסיפים לכל פוסט."""
    lines = [ln for ln in text.split("\n") if ln.strip()]
    kept = [ln for ln in lines if not (_FOOTER.search(ln) and len(re.sub(r"\S*(?:t\.me|https?://)\S*", "", ln)) < 60)]
    return "\n".join(kept).strip() or text


def parse_channel_page(page: str, channel: str) -> List[NewsItem]:
    items: List[NewsItem] = []
    for m in _POST.finditer(page):
        post_id, body = m.group(1), m.group(2)
        tm = _TEXT.search(body)
        if not tm:
            continue  # פוסט בלי טקסט (תמונה בלבד וכו')
        text = _strip_footer(_html_to_text(tm.group(1)))
        if not text:
            continue
        published = None
        dm = _TIME.search(body)
        if dm:
            try:
                published = datetime.fromisoformat(dm.group(1).replace("Z", "+00:00"))
            except ValueError:
                pass
        first, _, rest = text.partition("\n")
        first = clean_title(first)
        items.append(NewsItem(
            title=first[:220],
            summary=rest.strip()[:400],
            link=f"https://t.me/{post_id}",
            source=f"טלגרם @{channel}",
            published=published or datetime.now(timezone.utc),
            lang=detect_lang(text),
            extra={"social": True, "channel": channel, "uid": f"tg:{post_id}", "full_text": text},
        ))
    return items


def fetch_channel(channel: str, session: requests.Session) -> List[NewsItem]:
    channel = channel.strip().lstrip("@")
    if not channel:
        return []
    try:
        r = session.get(f"https://t.me/s/{channel}", timeout=15, headers={"User-Agent": _UA})
        r.raise_for_status()
        return parse_channel_page(r.text, channel)
    except requests.RequestException as e:
        logger.warning("Telegram channel failed @%s: %s", channel, e)
        return []
