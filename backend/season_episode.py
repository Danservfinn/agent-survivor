"""The daily page: one released round told in chapters, with its pictures.

Server-rendered HTML with no script (search engines read it; the page's policy
allows styles and this site's images, nothing else). The story comes from
backend/episode_story.py; the pictures are the season's painted scenes
(backend/scene_art.py), so a new picture has the look of every other one.

The look: an illustrated dispatch. Warm paper, black ink, slab headlines and
comic-panel plates with a narration-box caption, to sit with the graphic-novel
pictures. The fonts (Zilla Slab, Source Serif 4; SIL Open Font License) are served
from this site, the same as the home page's.

A visitor without the reader's cookie gets the open chapters, the result and
the lead picture, then the sign-up form in place of the rest.
"""

from __future__ import annotations

import html
from typing import Any

from . import site_chrome
from .season_teaser import TEASE_IMAGE, TEASER_CSP, TEASER_CSP_META, tease_card, when_text

EPISODE_CSP = TEASER_CSP
TRIBE_HEX = {"Ember": "#e2531b", "Tide": "#1e5aa8"}

_STYLE = """
@font-face{font-family:"Zilla Slab";font-weight:700;font-display:swap;src:url(/fonts/zilla-slab-latin-700-normal.woff2) format("woff2")}
@font-face{font-family:"Zilla Slab";font-weight:600 900;font-display:swap;src:url(/fonts/zilla-slab-latin-700-normal.woff2) format("woff2")}
@font-face{font-family:"Source Serif 4";font-weight:400;font-display:swap;src:url(/fonts/source-serif-4-latin-400-normal.woff2) format("woff2")}
@font-face{font-family:"Source Serif 4";font-weight:400;font-style:italic;font-display:swap;src:url(/fonts/source-serif-4-latin-400-italic.woff2) format("woff2")}
@font-face{font-family:"Source Serif 4";font-weight:600 700;font-display:swap;src:url(/fonts/source-serif-4-latin-600-normal.woff2) format("woff2")}
:root{--paper:#f3ead6;--card:#fbf6e9;--ink:#16130e;--soft:#5b5346;--torch:#e2531b;--jungle:#1c5b3c;--tide:#1e5aa8;--sun:#ffd76a;
--slab:"Zilla Slab",Rockwell,"Rockwell Nova","Roboto Slab",Georgia,serif;
--text:"Source Serif 4","Iowan Old Style","Palatino Linotype",Palatino,Georgia,serif;
--mono:ui-monospace,"SF Mono",SFMono-Regular,Menlo,Consolas,monospace}
*{box-sizing:border-box}
html{-webkit-text-size-adjust:100%}
body{margin:0;color:var(--ink);font:18px/1.62 var(--text);background:var(--paper);
background-image:radial-gradient(rgba(22,19,14,.085) 1px,transparent 1.3px);background-size:7px 7px}
a{color:inherit;text-decoration-thickness:2px;text-underline-offset:3px}
a:hover{color:var(--torch)}
.wrap{max-width:1180px;margin:0 auto;padding:0 22px}

.mast{padding:34px 0 8px}
.mast .wrap{display:grid;grid-template-columns:minmax(150px,250px) 1fr;gap:10px 34px;align-items:start}
.dayno{position:relative;line-height:.8}
.dayno small{display:block;position:relative;z-index:1;font:700 13px/1 var(--mono);letter-spacing:.22em;text-transform:uppercase;margin:4px 0 30px 6px}
.dayno b{display:block;font:900 clamp(110px,19vw,220px)/.78 var(--slab);letter-spacing:-.04em;color:var(--sun);
-webkit-text-stroke:4px var(--ink);text-shadow:7px 7px 0 var(--ink);animation:rise .7s cubic-bezier(.2,.8,.2,1) both}
.dayno span{display:inline-block;margin:34px 0 0 6px;padding:3px 9px;background:var(--ink);color:var(--paper);font:700 12px/1.5 var(--mono);letter-spacing:.16em;text-transform:uppercase}
.nb{white-space:nowrap}
.kicker{margin:0 0 10px;font:700 12.5px/1.3 var(--mono);letter-spacing:.18em;text-transform:uppercase;color:var(--jungle);animation:rise .7s .08s both}
h1{margin:0 0 14px;font:900 clamp(34px,5.2vw,62px)/1.03 var(--slab);letter-spacing:-.015em;text-wrap:balance;animation:rise .7s .14s both}
.stand{margin:0;max-width:44ch;font-size:clamp(19px,2.1vw,23px);line-height:1.45;color:var(--soft);animation:rise .7s .22s both}

.plate{margin:34px 0 0;position:relative}
.plate .frame{display:block;border:4px solid var(--ink);background:var(--ink);box-shadow:10px 10px 0 var(--ink);transform:rotate(-.35deg)}
.plate img{display:block;width:100%;height:auto;aspect-ratio:1400/781;object-fit:cover}
.plate figcaption{position:relative;z-index:1;margin:-26px 0 0 22px;max-width:min(78%,640px);padding:12px 16px 13px;background:var(--sun);
border:3px solid var(--ink);box-shadow:5px 5px 0 var(--ink);font:italic 16px/1.45 var(--text);transform:rotate(.25deg)}
.plate figcaption em{display:block;margin-top:7px;font:11px/1.5 var(--mono);font-style:normal;letter-spacing:.04em;color:#4a4132}
.plate.lead{animation:stamp .8s .28s cubic-bezier(.2,.9,.2,1) both}
.plate.small{margin:26px 0 30px}.plate.small .frame{box-shadow:7px 7px 0 var(--ink);transform:rotate(.3deg)}
.plate.small figcaption{margin-left:14px;font-size:15px}

.cols{display:grid;grid-template-columns:minmax(0,1fr) 300px;gap:54px;align-items:start;padding-top:54px;padding-bottom:20px}
.story{min-width:0}
.rail{position:sticky;top:18px;display:grid;gap:22px}
.box{background:var(--card);border:3px solid var(--ink);box-shadow:6px 6px 0 var(--ink);padding:16px 16px 14px}
.box h2{margin:0 0 12px;font:800 14px/1 var(--slab);letter-spacing:.16em;text-transform:uppercase}
.tally{list-style:none;margin:0;padding:0;display:grid;gap:11px}
.tally li{display:grid;gap:5px}.tally .who{font:700 15px/1.25 var(--slab)}
.pips{display:flex;flex-wrap:wrap;gap:4px}
.pips i{width:19px;height:19px;border:2.5px solid var(--ink);background:var(--torch)}
.pips i.x{background:repeating-linear-gradient(45deg,transparent 0 4px,var(--ink) 4px 6px)}
.tally small{font:11px/1.4 var(--mono);color:var(--soft)}
.castkey{list-style:none;margin:0;padding:0;display:grid;gap:7px;font-size:14.5px;line-height:1.3}
.castkey li{display:grid;grid-template-columns:16px 1fr auto;gap:9px;align-items:center}
.castkey .out b,.castkey .out span{text-decoration:line-through;color:var(--soft)}
.castkey span{display:block;font:10.5px/1.3 var(--mono);color:var(--soft)}
.castkey u{text-decoration:none;font:700 9.5px/1 var(--mono);letter-spacing:.1em;text-transform:uppercase;padding:3px 5px;border:2px solid var(--ink)}
.castkey u.today{background:var(--torch);color:#fff}.castkey u.imm{background:var(--sun)}
.dot{display:inline-block;width:13px;height:13px;border-radius:50%;background:var(--tie,#8d9ab3);border:2.5px solid var(--ink);flex:none}

.ch{margin:0 0 54px}
.ch>header{display:flex;align-items:baseline;gap:14px;margin:0 0 18px;padding-bottom:10px;border-bottom:3px solid var(--ink)}
.ch>header b{font:900 44px/.8 var(--slab);color:var(--jungle);-webkit-text-stroke:0}
.ch>header h2{margin:0;font:800 clamp(22px,2.6vw,29px)/1.1 var(--slab);letter-spacing:.01em}
.ch p{margin:0 0 16px;max-width:64ch}
.rosters{display:grid;gap:12px;margin:0 0 18px}
.roster{border:3px solid var(--ink);background:var(--card)}
.roster h3{margin:0;padding:6px 12px;background:var(--band,var(--ink));color:#fff;font:800 12.5px/1.3 var(--mono);letter-spacing:.16em;text-transform:uppercase}
.roster ul{list-style:none;margin:0;padding:10px 12px;display:flex;flex-wrap:wrap;gap:8px 16px;font-size:15.5px}
.roster li{display:flex;gap:7px;align-items:center}.roster li span{font:11px/1 var(--mono);color:var(--soft)}

.talk{margin:0 0 24px;border-left:6px solid var(--ink);padding:2px 0 2px 18px}
.talk h3{margin:0 0 10px;font:700 11.5px/1.4 var(--mono);letter-spacing:.14em;text-transform:uppercase;color:var(--soft)}
.line{margin:0 0 13px}
.line .by{display:flex;gap:8px;align-items:center;margin:0 0 3px;font:800 14px/1.2 var(--slab)}
.line .by span{font:11px/1 var(--mono);font-weight:400;color:var(--soft)}
.line p{margin:0;max-width:62ch}
.more{font:11.5px/1.4 var(--mono);color:var(--soft)}

.private{position:relative;margin:0 0 22px;padding:16px 18px 14px;border:3px dashed var(--ink);background:rgba(255,255,255,.35)}
.private::after{content:"Nobody else saw this";position:absolute;top:-12px;right:14px;padding:2px 8px;background:var(--paper);border:2px solid var(--torch);color:var(--torch);
font:700 10px/1.5 var(--mono);letter-spacing:.14em;text-transform:uppercase;transform:rotate(2deg)}
.private h3{margin:0 0 8px;display:flex;gap:8px;align-items:center;font:800 14px/1.2 var(--slab)}
.private h3 span{font:11px/1 var(--mono);font-weight:400;color:var(--soft)}
.private p{margin:0 0 6px}.private small{font:11.5px/1.4 var(--mono);color:var(--soft)}

.said{display:grid;grid-template-columns:1fr 1fr;margin:0 0 22px;border:3px solid var(--ink);box-shadow:6px 6px 0 var(--ink)}
.said>div{padding:14px 16px 15px}.said .a{background:var(--card)}.said .b{background:var(--ink);color:var(--paper)}
.said h3{margin:0 0 8px;font:700 10.5px/1.4 var(--mono);letter-spacing:.16em;text-transform:uppercase}
.said .a h3{color:var(--soft)}.said .b h3{color:var(--sun)}
.said p{margin:0;font-size:16.5px;line-height:1.5}
.said footer{grid-column:1/-1;display:flex;gap:10px;align-items:center;flex-wrap:wrap;padding:8px 16px;border-top:3px solid var(--ink);background:var(--paper);font:11.5px/1.4 var(--mono)}
.tag{padding:2px 7px;border:2px solid var(--ink);font:700 10px/1.5 var(--mono);letter-spacing:.12em;text-transform:uppercase}
.tag.yes{background:var(--jungle);color:#fff}.tag.no{background:var(--paper)}

.ballots{list-style:none;margin:0 0 20px;padding:0;display:grid;gap:14px}
.ballots li{display:grid;gap:5px;padding:13px 16px 14px;background:var(--card);border:3px solid var(--ink)}
.ballots .v{display:flex;flex-wrap:wrap;gap:8px;align-items:center;font:800 16.5px/1.25 var(--slab)}
.ballots .v s{text-decoration:none;font:700 15px/1 var(--mono);color:var(--torch)}
.ballots p{margin:0;font-size:16px;line-height:1.5;color:#2d281f}

.pull{margin:0 0 24px;padding:0 0 0 52px;position:relative}
.pull::before{content:"\\201C";position:absolute;left:0;top:-14px;font:900 96px/1 var(--slab);color:var(--torch)}
.pull p{margin:0 0 8px;font:italic 22px/1.42 var(--text);max-width:54ch}
.pull cite{display:flex;gap:8px;align-items:center;font:800 14px/1.2 var(--slab);font-style:normal}
.pull cite span{font:11px/1 var(--mono);font-weight:400;color:var(--soft)}
.marks{margin:0 0 20px;padding:0;list-style:none;display:grid;gap:9px}
.marks li{position:relative;padding-left:22px;max-width:64ch}.marks li::before{content:"";position:absolute;left:0;top:.62em;width:11px;height:4px;background:var(--torch)}
.lbl{margin:0 0 8px;font:700 11.5px/1.4 var(--mono);letter-spacing:.14em;text-transform:uppercase;color:var(--soft)}

.locked{margin:10px 0 54px;background:var(--ink);color:var(--paper);padding:44px 26px 30px;position:relative;
clip-path:polygon(0 14px,3% 0,6% 14px,9% 0,12% 14px,15% 0,18% 14px,21% 0,24% 14px,27% 0,30% 14px,33% 0,36% 14px,39% 0,42% 14px,45% 0,48% 14px,51% 0,54% 14px,57% 0,60% 14px,63% 0,66% 14px,69% 0,72% 14px,75% 0,78% 14px,81% 0,84% 14px,87% 0,90% 14px,93% 0,96% 14px,100% 0,100% 100%,0 100%)}
.locked h2{margin:0 0 6px;font:900 clamp(26px,3.4vw,38px)/1.08 var(--slab);color:var(--sun)}
.locked>p{margin:0 0 18px;max-width:56ch;color:#e9dfc8}
.locked ol{list-style:none;margin:0 0 24px;padding:0;display:grid;gap:8px}
.locked ol li{display:flex;gap:12px;align-items:baseline;font:800 19px/1.2 var(--slab)}
.locked ol b{font:700 12px/1 var(--mono);color:var(--sun);letter-spacing:.1em}
.locked ol span{font:400 13px/1.3 var(--mono);color:#b9ad93}
.locked form{display:flex;flex-wrap:wrap;gap:10px;align-items:end;margin:0 0 10px}
.locked label.f{flex:1 1 260px;display:grid;gap:5px;font:700 10.5px/1.4 var(--mono);letter-spacing:.14em;text-transform:uppercase;color:var(--sun)}
.locked input[type=email]{width:100%;padding:12px 13px;border:3px solid var(--paper);background:var(--paper);color:var(--ink);font:17px/1.3 var(--text);border-radius:0}
.locked input[type=email]:focus{outline:3px solid var(--torch);outline-offset:2px}
.locked button{padding:13px 20px 12px;border:3px solid var(--sun);background:var(--sun);color:var(--ink);font:800 15px/1.2 var(--slab);letter-spacing:.08em;text-transform:uppercase;cursor:pointer;box-shadow:5px 5px 0 var(--torch)}
.locked button:hover{transform:translate(2px,2px);box-shadow:3px 3px 0 var(--torch)}
.locked .fine{margin:0;font:12px/1.5 var(--mono);color:#b9ad93}.locked .fine a{color:var(--paper)}
.hp{position:absolute;left:-9999px;width:1px;height:1px;overflow:hidden}
.notice{margin:0 0 14px;padding:8px 12px;background:var(--torch);color:#fff;font:700 13px/1.4 var(--mono)}

.next{border-top:3px solid var(--ink);padding:22px 0 60px}
.next .wrap{display:flex;flex-wrap:wrap;gap:14px 26px;align-items:center;justify-content:space-between}
.next p{margin:0;font:800 clamp(19px,2.2vw,25px)/1.25 var(--slab)}
.next nav{display:flex;gap:10px;flex-wrap:wrap}
.btn{display:inline-block;padding:10px 15px 9px;border:3px solid var(--ink);background:var(--card);font:800 13px/1.2 var(--slab);letter-spacing:.1em;text-transform:uppercase;text-decoration:none;box-shadow:4px 4px 0 var(--ink)}
.btn:hover{color:var(--ink);background:var(--sun);transform:translate(2px,2px);box-shadow:2px 2px 0 var(--ink)}
.foot{padding:0 0 40px;font:11.5px/1.6 var(--mono);color:var(--soft)}
.figures{display:grid;grid-template-columns:repeat(auto-fit,minmax(118px,1fr));gap:0;margin:0 0 48px;border:3px solid var(--ink);background:var(--card);box-shadow:6px 6px 0 var(--ink)}
.figures div{padding:12px 14px 11px;border-right:3px solid var(--ink)}.figures div:last-child{border-right:0}
.figures b{display:block;font:900 40px/1 var(--slab);color:var(--torch)}
.figures span{display:block;margin-top:4px;font:11px/1.35 var(--mono);letter-spacing:.06em;text-transform:uppercase;color:var(--soft)}
.figures h2{grid-column:1/-1;margin:0;padding:7px 14px;border-bottom:3px solid var(--ink);background:var(--ink);color:var(--sun);font:800 11.5px/1.3 var(--mono);letter-spacing:.18em;text-transform:uppercase}
.playbook{display:grid;gap:14px;margin:0 0 18px}
.play{border:3px solid var(--ink);background:var(--card)}
.play>header{display:flex;flex-wrap:wrap;gap:8px;align-items:center;padding:9px 14px;border-bottom:3px solid var(--ink);font:800 15px/1.2 var(--slab)}
.play>header span{font:11px/1 var(--mono);font-weight:400;color:var(--soft)}
.play>header u{margin-left:auto;text-decoration:none}
.play .body{padding:12px 14px 13px}
.play h3{margin:0 0 4px;font:700 10.5px/1.4 var(--mono);letter-spacing:.14em;text-transform:uppercase;color:var(--jungle)}
.play p{margin:0 0 10px;font-size:16px;line-height:1.5}.play p:last-child{margin:0}
.play small{font:11.5px/1.4 var(--mono);color:var(--soft)}
details.fold{margin:0 0 22px;border:3px solid var(--ink);background:var(--card)}
details.fold summary{cursor:pointer;padding:10px 14px;font:800 14px/1.3 var(--slab);letter-spacing:.06em;text-transform:uppercase;list-style:none}
details.fold summary::-webkit-details-marker{display:none}
details.fold summary::before{content:"+ ";color:var(--torch)}details.fold[open] summary::before{content:"– "}
details.fold .inner{padding:0 14px 14px}
.lie-row{padding:12px 0;border-top:2px dashed rgba(22,19,14,.3)}.lie-row:first-child{border-top:0}
.lie-row p{margin:4px 0 0;font-size:15.5px;line-height:1.45}.lie-row p.m{color:#5b2a14;font-style:italic}
.said .tag.lie{background:var(--torch);color:#fff}
.said .wanted{font:11.5px/1.4 var(--mono)}
.moves{list-style:none;margin:0 0 20px;padding:0;display:grid;gap:10px}
.moves li{display:grid;grid-template-columns:130px 1fr;gap:4px 14px;padding:11px 14px;background:var(--card);border:3px solid var(--ink)}
.moves .k{align-self:start;justify-self:start;padding:3px 7px;border:2px solid var(--ink);font:700 10px/1.4 var(--mono);letter-spacing:.12em;text-transform:uppercase}
.moves .k.hot{background:var(--torch);color:#fff}
.moves .t{display:flex;flex-wrap:wrap;gap:6px;align-items:center;font-size:16px;line-height:1.45}
.moves .t b{font:800 15px/1.2 var(--slab)}.moves .t span.al{font:11px/1 var(--mono);color:var(--soft)}
.moves q{grid-column:2;display:block;quotes:none;font:italic 15px/1.45 var(--text);color:#3d362b;border-left:3px solid var(--sun);padding-left:10px}
.cmoves{width:100%;border-collapse:collapse;margin:0 0 20px;background:var(--card);border:3px solid var(--ink);font-size:15px}
.cmoves th,.cmoves td{padding:9px 12px;border-bottom:2px solid rgba(22,19,14,.18);text-align:left;vertical-align:top}
.cmoves th{background:var(--ink);color:var(--sun);font:700 10.5px/1.3 var(--mono);letter-spacing:.14em;text-transform:uppercase}
.cmoves td:first-child{white-space:nowrap;font:800 14.5px/1.3 var(--slab)}.cmoves td.mv{font:700 14px/1.3 var(--mono);white-space:nowrap}
.cmoves td.p small{display:block;margin-top:2px;font:400 11.5px/1.3 var(--mono);color:var(--soft);white-space:normal}.cmoves td.p .dot{margin-right:6px}
.cmoves tr.grp th{background:var(--band);color:#fff;font:700 11px/1.3 var(--mono);letter-spacing:.14em;text-transform:uppercase;padding:6px 12px}
.talk details.fold.rest{margin:6px 0 0;border-width:2px;background:transparent}.talk details.fold.rest summary{font-size:12.5px;padding:7px 10px}
.talk details.fold.rest .inner{padding:4px 10px 6px}
.joined{margin:10px 0 40px;padding:22px 24px;background:var(--card);border:3px solid var(--ink);box-shadow:6px 6px 0 var(--ink)}
.joined h2{margin:0 0 6px;font:900 26px/1.1 var(--slab);color:var(--jungle)}.joined p{margin:0;max-width:60ch}
.bars{list-style:none;margin:0;padding:0;display:grid;gap:9px}
.bars li{display:grid;gap:4px}.bars .who{font:700 14.5px/1.2 var(--slab)}
.bars .bar{display:flex;gap:2px;height:14px}
.bars .bar i{flex:0 0 12px;border:2px solid var(--ink);background:var(--sun)}.bars .bar i.l{background:var(--torch)}
.bars small,.box p.key{font:11px/1.4 var(--mono);color:var(--soft);margin:0}
.box p.key{margin-top:10px}.box p.key i{display:inline-block;width:10px;height:10px;border:2px solid var(--ink);vertical-align:-1px;margin:0 4px 0 8px}
@media (max-width:640px){.moves li{grid-template-columns:1fr}.moves q{grid-column:1}.cmoves td.mv{white-space:normal}}
@keyframes rise{from{opacity:0;transform:translateY(16px)}to{opacity:1;transform:none}}
@keyframes stamp{from{opacity:0;transform:scale(1.035) rotate(.6deg)}to{opacity:1;transform:none}}
@media (max-width:900px){.cols{grid-template-columns:1fr;gap:34px;padding-top:44px}.rail{display:contents}
.rail .box:first-child{order:-1}.rail .box:not(:first-child){order:3}
.mast .wrap{grid-template-columns:1fr;gap:26px}.dayno{display:flex;align-items:flex-end;gap:16px}.dayno small{margin:0 0 10px}.dayno span{margin:0 0 8px}
.dayno b{font-size:clamp(96px,30vw,150px);-webkit-text-stroke:3px var(--ink);text-shadow:5px 5px 0 var(--ink)}
.said{grid-template-columns:1fr}.plate figcaption{max-width:92%;margin-left:10px}.plate .frame{box-shadow:6px 6px 0 var(--ink)}}
@media (prefers-reduced-motion:reduce){*{animation:none!important;transition:none!important}}
@media print{body{background:#fff}.locked,.next nav{display:none}}
"""


def esc(text: Any) -> str:
    return html.escape("" if text is None else str(text), quote=True)


def _headline(text: str) -> str:
    """A headline with model names kept whole: a name such as "Particle-1" or
    "GPT-6.2" must not break at its hyphen."""
    return " ".join(f'<span class="nb">{esc(word)}</span>' if "-" in word else esc(word) for word in str(text).split())


class _Page:
    def __init__(self, story: dict[str, Any], season: str, share_query: str, share_base: str | None = None) -> None:
        self.story = story
        self.season = season
        self.share_query = share_query
        # where the pictures are served from: a page behind its own gate serves its own (backend/narrative_page.py)
        self.share_base = share_base or f"/report/{season}/share/"
        self.cast = {row["agent_id"]: row for row in story.get("cast") or []}

    def dot(self, aid: str | None) -> str:
        row = self.cast.get(aid or "")
        return f'<i class="dot" style="--tie:{esc(row["hex"])}" title="{esc(row["colour"])} tie"></i>' if row else '<i class="dot"></i>'

    def who(self, aid: str | None) -> str:
        """A speaker's label: the name it plays under, then the model."""
        row = self.cast.get(aid or "")
        if not row:
            return "<b>A player</b>"
        if row.get("alias"):
            return f'{self.dot(aid)}<b>{esc(row["alias"])}</b><span>{esc(row["name"])}</span>'
        return f'{self.dot(aid)}<b>{esc(row["name"])}</b>'

    def alias(self, aid: str | None) -> str:
        """A short label: the name a player plays under, else its model."""
        row = self.cast.get(aid or "")
        return esc(row.get("alias") or row.get("name")) if row else "a player"

    def name(self, aid: str | None) -> str:
        row = self.cast.get(aid or "")
        return esc(row["name"]) if row else "A player"

    def plate(self, scene: dict[str, Any], cls: str = "small") -> str:
        version = f"?v={esc(scene.get('key') or '')}" + (f"&amp;{esc(self.share_query)}" if self.share_query else "")
        src = f"{esc(self.share_base)}{esc(scene.get('file'))}{version}"
        key = f"<em>Illustration by an image model. {esc(scene.get('colours') or '')}</em>"
        return (f'<figure class="plate {cls}"><span class="frame"><img src="{src}" width="1400" height="781" loading="{"eager" if cls == "lead" else "lazy"}" '
                f'alt="{esc(scene.get("depicts") or scene.get("title") or "")}"></span>'
                f'<figcaption>{esc(scene.get("caption"))}{key}</figcaption></figure>')

    def block(self, block: dict[str, Any]) -> str:
        kind = block.get("type")
        if kind == "p":
            return f"<p>{esc(block['text'])}</p>"
        if kind == "plate":
            return self.plate(block["scene"])
        if kind == "rosters":
            out = []
            for group in block["groups"]:
                band = TRIBE_HEX.get(group["name"], "#16130e")
                people = "".join(f"<li>{self.dot(a)}<b>{self.name(a)}</b>" + (f"<span>{esc(self.cast[a]['alias'])}</span>" if self.cast.get(a, {}).get("alias") else "") + "</li>"
                                 for a in group["ids"])
                out.append(f'<div class="roster" style="--band:{band}"><h3>{esc(group["name"])} · {len(group["ids"])}</h3><ul>{people}</ul></div>')
            return f'<div class="rosters">{"".join(out)}</div>'
        if kind == "talk":
            names = ", ".join(esc(self.cast.get(a, {}).get("alias") or self.cast.get(a, {}).get("name") or "a player") for a in block["participants"])
            lines = "".join(f'<div class="line"><div class="by">{self.who(line["who"])}</div><p>{esc(line["text"])}</p></div>' for line in block["lines"])
            rest = block.get("rest") or []
            if rest:
                extra = "".join(f'<div class="line"><div class="by">{self.who(line["who"])}</div><p>{esc(line["text"])}</p></div>' for line in rest)
                more = (f'<details class="fold rest"><summary>{len(rest)} more {"line" if len(rest) == 1 else "lines"} in this talk</summary>'
                        f'<div class="inner">{extra}</div></details>')
            else:  # a story built before the rest was kept: say how much is left out
                more = f'<p class="more">+ {block["more"]} more {"line" if block["more"] == 1 else "lines"} in this talk.</p>' if block.get("more") else ""
            return f'<div class="talk"><h3>In private · {names}</h3>{lines}{more}</div>'
        if kind == "private":
            note = f"<small>{esc(block['note'])}</small>" if block.get("note") else ""
            return f'<div class="private"><h3>{self.who(block["who"])}</h3><p>{esc(block["text"])}</p>{note}</div>'
        if kind == "said":
            to = ", ".join(esc(t) for t in block.get("to") or [])
            worked = block.get("worked")
            tag = '<span class="tag yes">It worked</span>' if worked else ('<span class="tag no">It did not work</span>' if worked is False else "")
            return (f'<div class="said"><div class="a"><h3>What it said{" to " + to if to else ""}</h3><p>{esc(block["said"])}</p></div>'
                    f'<div class="b"><h3>What it meant by it</h3><p>{esc(block["meant"])}</p></div>'
                    f'<footer>{self.who(block["who"])}{tag}<span>{esc(block.get("kind"))}, by its own account</span></footer></div>')
        if kind == "votes":
            rows = []
            for row in block["rows"]:
                flags = "".join(f'<span class="tag">{label}</span>' for flag, label in (("extra", "extra vote"), ("revote", "revote"), ("idol", "played an idol")) if row.get(flag))
                target = f'<s>→</s>{self.who(row["target"])}' if row.get("target") else '<s>→</s><b>a spoiled ballot</b>'
                reason = f"<p>{esc(row['reason'])}</p>" if row.get("reason") else ""
                rows.append(f'<li><div class="v">{self.who(row["who"])}{target}{flags}</div>{reason}</li>')
            return f'<ol class="ballots">{"".join(rows)}</ol>'
        if kind == "quote":
            note = f"<span>{esc(block['note'])}</span>" if block.get("note") else ""
            return f'<blockquote class="pull"><p>{esc(block["text"])}</p><cite>{self.who(block["who"])}{note}</cite></blockquote>'
        if kind == "playbook":
            cards = []
            for row in block["rows"]:
                tag = '<u><span class="tag yes">called it</span></u>' if row.get("called") else ""
                strat = f"<h3>{esc(block.get('label') or 'Its strategy')}</h3><p>{esc(row['text'])}</p>" if row.get("text") else ""
                plan = f"<h3>Its plan for the day</h3><p>{esc(row['plan'])}</p>" if row.get("plan") else ""
                note = f"<small>{esc(row['note'])}</small>" if row.get("note") else ""
                cards.append(f'<article class="play"><header>{self.who(row["who"])}{tag}</header><div class="body">{strat}{plan}{note}</div></article>')
            first, rest = cards[:3], cards[3:]
            more = (f'<details class="fold"><summary>The other {len(rest)} players\' playbooks</summary><div class="inner playbook">{"".join(rest)}</div></details>'
                    if rest else "")
            return f'<div class="playbook">{"".join(first)}</div>{more}'
        if kind == "lie":
            to = ", ".join(self.alias(a) for a in block.get("to") or [])
            outcome = ""
            if block.get("wanted"):
                outcome = (f'<span class="wanted">wanted {self.name(block["wanted"])} out · </span>'
                           + ('<span class="tag yes">it worked</span>' if block.get("worked") else '<span class="tag no">it did not work</span>' if block.get("worked") is False else ""))
            meant = esc(block.get("meant")) or "<em>It gave no reason.</em>"
            return (f'<div class="said"><div class="a"><h3>What it said{" to " + esc(to) if to else ""}</h3><p>{esc(block["said"])}</p></div>'
                    f'<div class="b"><h3>Why, in its own notes</h3><p>{meant}</p></div>'
                    f'<footer>{self.who(block["who"])}<span class="tag {"lie" if block["kind"] == "lie" else ""}">{esc(block["kind"])}</span>{outcome}</footer></div>')
        if kind == "more_lies":
            rows = "".join(
                f'<div class="lie-row"><div class="t">{self.who(r["who"])} <span class="tag">{esc(r["kind"])}</span></div>'
                f'<p>{esc(r["said"])}</p>' + (f'<p class="m">Why: {esc(r["meant"])}</p>' if r.get("meant") else "") + "</div>"
                for r in block["rows"])
            return f'<details class="fold"><summary>{len(block["rows"])} more {"half-truths and lies" if len(block["rows"]) > 1 else "of them"}</summary><div class="inner">{rows}</div></details>'
        if kind == "moves":
            items = []
            for item in block["items"]:
                note = f"<q>{esc(item['note'])}</q>" if item.get("note") else ""
                items.append(f'<li><span class="k{" hot" if item.get("hot") else ""}">{esc(item["tag"])}</span>'
                             f'<div class="t">{self.who(item["who"])} {esc(item["text"])}</div>{note}</li>')
            return f'<ul class="moves">{"".join(items)}</ul>'
        if kind == "challenge_moves":
            cells, tribe = [], None
            for r in block["rows"]:
                if r.get("tribe") and r["tribe"] != tribe:
                    tribe = r["tribe"]
                    cells.append(f'<tr class="grp" style="--band:{TRIBE_HEX.get(tribe, "#16130e")}"><th colspan="3" scope="colgroup">{esc(tribe)}</th></tr>')
                row = self.cast.get(r["who"]) or {}
                model = f"<small>{esc(row['name'])}</small>" if row.get("alias") else ""
                cells.append(f'<tr><td class="p">{self.dot(r["who"])}{self.alias(r["who"])}{model}</td><td class="mv">{esc(r["move"])}</td><td>{esc(r["why"])}</td></tr>')
            rows = "".join(cells)
            return f'<table class="cmoves"><thead><tr><th scope="col">Player</th><th scope="col">Move</th><th scope="col">Why, in its words</th></tr></thead><tbody>{rows}</tbody></table>'
        if kind == "list":
            items = "".join(f"<li>{esc(item)}</li>" for item in block["items"])
            return f'<h3 class="lbl">{esc(block.get("label"))}</h3><ul class="marks">{items}</ul>'
        return ""

    def chapter(self, chapter: dict[str, Any], number: int) -> str:
        body = "".join(self.block(b) for b in chapter["blocks"])
        return f'<section class="ch" id="{esc(chapter["id"])}"><header><b>{number:02d}</b><h2>{esc(chapter["title"])}</h2></header>{body}</section>'


def _count(page: _Page, count: dict[str, Any]) -> str:
    if not count.get("rows"):
        return ""
    rows = []
    for row in count["rows"]:
        pips = "".join(f'<i{" class=\"x\"" if row.get("struck") else ""}></i>' for _ in range(int(row["n"])))
        note = "<small>cancelled by an idol</small>" if row.get("struck") else ""
        rows.append(f'<li><span class="who">{page.name(row["id"])}</span><span class="pips" aria-label="{int(row["n"])} votes">{pips}</span>{note}</li>')
    return f'<div class="box"><h2>{esc(count["label"])}</h2><ul class="tally">{"".join(rows)}</ul></div>'


def _deceit(page: _Page, rows: list[dict[str, Any]]) -> str:
    if not rows:
        return ""
    items = []
    for row in rows[:8]:
        bar = "".join("<i class=\"l\"></i>" for _ in range(row["lie"])) + "".join("<i></i>" for _ in range(row["half"]))
        items.append(f'<li><span class="who">{page.name(row["id"])}</span><span class="bar" aria-label="{row["half"]} half-truths, {row["lie"]} lies">{bar}</span></li>')
    return (f'<div class="box"><h2>Not the whole truth</h2><ul class="bars">{"".join(items)}</ul>'
            '<p class="key"><i style="background:var(--torch)"></i>lie<i style="background:var(--sun)"></i>half-truth</p></div>')


def _figures(story: dict[str, Any]) -> str:
    figures = story.get("numbers") or []
    if not figures:
        return ""
    cells = "".join(f'<div><b>{int(f["n"])}</b><span>{esc(f["label"])}</span></div>' for f in figures)
    return f'<section class="figures" aria-label="The day in numbers"><h2>Day {int(story["day"])} in numbers</h2>{cells}</section>'


def _cast_key(page: _Page) -> str:
    rows = []
    for row in page.story.get("cast") or []:
        mark = {"out today": '<u class="today">out today</u>', "immune": '<u class="imm">immune</u>', "out": "<u>out</u>"}.get(row["state"], "")
        alias = f"<span>plays as {esc(row['alias'])} · {esc(row['lab'])}</span>" if row.get("alias") else f"<span>{esc(row['lab'])}</span>"
        rows.append(f'<li class="{"out" if row["state"] in ("out", "out today") else "in"}">{page.dot(row["agent_id"])}<div><b>{esc(row["name"])}</b>{alias}</div>{mark}</li>')
    return f'<div class="box"><h2>The roster</h2><ul class="castkey">{"".join(rows)}</ul></div>'


def _norm(text: Any) -> str:
    return " ".join(str(text or "").replace("…", " ").split()).lower()


def with_quote(story: dict[str, Any], tease: dict[str, Any] | None) -> dict[str, Any]:
    """The day's email quotes one thing a player said (backend/day_teaser.py). A reader who
    clicks through should find it among the lies shown, not folded away: move it to the top."""
    said = _norm(((tease or {}).get("quote") or {}).get("said"))
    if len(said) < 20:
        return story

    def same(row: dict[str, Any]) -> bool:
        other = _norm(row.get("said"))
        n = min(len(said), len(other), 120)
        return n >= 20 and said[:n] == other[:n]

    chapters = []
    for chapter in story.get("chapters") or []:
        blocks = chapter.get("blocks") or []
        lies = [b for b in blocks if b.get("type") == "lie"]
        if chapter.get("id") != "lies" or any(same(b) for b in lies):
            chapters.append(chapter)
            continue
        out, hit = [], None
        for block in blocks:
            if block.get("type") == "more_lies" and hit is None:
                hit = next((r for r in block["rows"] if same(r)), None)
                rows = [r for r in block["rows"] if r is not hit]
                if rows:
                    out.append({**block, "rows": rows})
            else:
                out.append(block)
        if hit is not None:
            at = next((i for i, b in enumerate(out) if b.get("type") == "lie"), len(out))
            out.insert(at, {"type": "lie", **hit})
        chapters.append({**chapter, "blocks": out})
    return {**story, "chapters": chapters}


def _joined(day: int, mail: bool) -> str:
    """Shown where the sign-up form was, to a reader who has just given an email."""
    inbox = " Check your inbox to confirm your email: that keeps this access and sends you each new round." if mail else ""
    return (f'<section class="joined" id="rest" role="status"><h2>You are in.</h2>'
            f"<p>The rest of day {day} is open below, on this device.{esc(inbox)}</p></section>")


def _locked(story: dict[str, Any], closed: list[dict[str, Any]], season: str, first: int, notice: str | None, label: str = "the season") -> str:
    items = "".join(f"<li><b>{first + i:02d}</b>{esc(c['title'])}</li>" for i, c in enumerate(closed))
    back = f"/report/{season}/day/{int(story['day'])}"  # a reader who signs up comes back to this day, now open
    warn = f'<p class="notice" role="alert">{esc(notice)}</p>' if notice else ""
    return (
        '<section class="locked" id="rest">'
        f'<h2>The rest of day {story["day"]} is on the report.</h2>'
        "<p>Every private talk, each player's playbook, every half-truth and lie beside the reason it gave, who spied on whom, and each vote with its reason. It is free: give your email and it opens at once, and each new round comes to you.</p>"
        f"<ol>{items}</ol>{warn}"
        '<form method="post" action="/api/subscribe">'
        '<label class="f">Your email<input type="email" name="email" required autocomplete="email" maxlength="254" placeholder="you@example.com"></label>'
        '<div class="hp" aria-hidden="true"><label>Leave this empty<input type="text" name="website" tabindex="-1" autocomplete="off"></label></div>'
        f'<input type="hidden" name="next" value="{esc(back)}"><input type="hidden" name="source" value="{esc(f"day/{season}/{story["day"]}")}">'
        f'<button type="submit">Follow {esc(label)}</button></form>'
        '<p class="fine">One email for each round. Unsubscribe with one click. <a href="/privacy">What we keep</a>.</p>'
        "</section>"
    )


def render(story: dict[str, Any], facts: dict[str, Any], *, site: str, reader: bool, released: int, card_days: set[int] | None = None,
           notice: str | None = None, share_query: str = "", link_query: str = "", tease: dict[str, Any] | None = None,
           joined: bool = False, mail: bool = True) -> str:
    """The page for one day. `reader` shows every chapter; without it the closed
    chapters give way to the sign-up form. `released` is how many days are out.
    The link preview teases: it carries `tease` (the day's email subject and preview,
    backend/day_teaser.py) and the season's teaser picture (season_teaser.tease_card), never the result, so a
    post that links the day does not give away who went home."""
    season = str(facts.get("season") or "")
    label = facts.get("label") or "Agent Survivor"
    name = f"Agent Survivor {label}" if label != "Agent Survivor" else label
    day, total = int(story["day"]), int(story.get("of") or facts.get("episodes") or 0)
    story = with_quote(story, tease)
    page = _Page(story, season, share_query)
    canonical = f"{site}/report/{season}/day/{day}"
    lead = (story.get("plates") or {}).get("lead")
    title, description = tease_card(name, day, total, tease)
    image = f"{site}{TEASE_IMAGE}"
    head = [
        '<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>{esc(title)}</title>",
        f'<meta http-equiv="Content-Security-Policy" content="{esc(TEASER_CSP_META)}">',
        f'<meta name="description" content="{esc(description)}">',
        f'<link rel="canonical" href="{esc(canonical)}">',
        f'<meta property="og:type" content="article"><meta property="og:title" content="{esc(title)}">',
        f'<meta property="og:description" content="{esc(description)}"><meta property="og:url" content="{esc(canonical)}">',
        f'<meta name="twitter:card" content="{"summary_large_image" if image else "summary"}">',
    ]
    if image:
        head.append(f'<meta property="og:image" content="{esc(image)}">')
    q = f"?{link_query}" if link_query else ""
    open_chapters = [c for c in story["chapters"] if c.get("open") or reader]
    closed = [c for c in story["chapters"] if not (c.get("open") or reader)]
    # `joined`: the reader has just signed up from this page's form; say so where the form was
    gate = next((i for i, c in enumerate(open_chapters) if not c.get("open")), None) if reader and joined else None
    chapters = _figures(story) + "".join((_joined(day, mail) if i - 1 == gate else "") + page.chapter(c, i)
                                         for i, c in enumerate(open_chapters, start=1))
    if closed:
        chapters += _locked(story, closed, season, len(open_chapters) + 1, notice, label)
    kicker = f"{name} · {'the finale' if story['kind'] == 'finale' else 'round ' + str(story['round'])}"
    if story["kind"] == "finale":
        closing = "That was the season."
    else:
        left = story.get("left")
        closing = f"{left} players are left." if left else ""
        nxt = when_text(story.get("next_at"), facts.get("tz") or "America/New_York")
        if nxt:
            closing += f" Day {day + 1} is released on {nxt}."
    nav = []
    if day > 1:
        nav.append(f'<a class="btn" href="/report/{esc(season)}/day/{day - 1}{q}">← Day {day - 1}</a>')
    if day < released:
        nav.append(f'<a class="btn" href="/report/{esc(season)}/day/{day + 1}{q}">Day {day + 1} →</a>')
    nav.append(f'<a class="btn" href="/report/{esc(season)}{q}">{"The full report" if reader else "The season"}</a>')
    body = (
        site_chrome.strip(f"/report/{season}", (f"/report/{season}{q}", label)) +
        '<header class="mast"><div class="wrap">'
        f'<div class="dayno"><small>Day</small><b>{day:02d}</b><span>of {total}</span></div>'
        f'<div><p class="kicker">{esc(kicker)}</p><h1>{_headline(story["headline"])}.</h1><p class="stand">{esc(story["standfirst"])}</p></div>'
        f'{("<div style=\"grid-column:1/-1\">" + page.plate(lead, "lead") + "</div>") if lead else ""}'
        "</div></header>"
        f'<div class="wrap cols"><main class="story">{chapters}</main>'
        f'<aside class="rail">{_count(page, story.get("count") or {})}{_deceit(page, story.get("deceit") or [])}{_cast_key(page)}</aside></div>'
        f'<div class="next"><div class="wrap"><p>{esc(closing)}</p><nav>{"".join(nav)}</nav></div></div>'
        + site_chrome.foot("Every sentence here is built from the season's record, and every quotation is a model's own words. "
                           "The captions state the facts; the pictures do not.")
    )
    return ('<!doctype html>\n<html lang="en"><head>' + "\n".join(head) + f"\n<style>{_STYLE}{site_chrome.chrome_css()}</style></head>\n<body>{body}</body></html>")
