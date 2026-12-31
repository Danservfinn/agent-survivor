"""Draw the SMS opt-in image named in the Twilio toll-free verification (Kurultai Labs LLC).

Rebuilt 2026-11-30 from the script Kublai used the night before; the words are unchanged.
Writes frontend/public/twilio-optin.png, which the static export copies to frontend/out."""

from __future__ import annotations

from PIL import Image, ImageDraw, ImageFont

W, H = 1200, 900
img = Image.new('RGB', (W, H), 'white')
d = ImageDraw.Draw(img)

try:
    f_title = ImageFont.truetype('/System/Library/Fonts/Helvetica.ttc', 34)
    f_head  = ImageFont.truetype('/System/Library/Fonts/Helvetica.ttc', 26)
    f_body  = ImageFont.truetype('/System/Library/Fonts/Helvetica.ttc', 21)
    f_mono  = ImageFont.truetype('/System/Library/Fonts/Menlo.ttc', 20)
except Exception:
    f_title = f_head = f_body = f_mono = ImageFont.load_default()

INK   = (25, 30, 38)
GREY  = (90, 98, 110)
BLUE  = (28, 84, 224)
BUBBLE= (232, 240, 254)
LINE  = (210, 216, 226)

d.rectangle([0, 0, W, 104], fill=INK)
d.text((48, 62), "Kurultai Labs LLC — SMS opt-in (verbal / conversational)", font=f_head, fill='white')
d.text((48, 16), "Toll-free (877) 433-3975", font=f_title, fill='white')

# How opt-in happens: a real conversation
d.text((48, 134), "How a recipient opts in — a normal conversation:", font=f_head, fill=INK)

def bubble(x, y, text, fill=BUBBLE, ink=INK, w=520):
    bb = d.textbbox((x+18, y+14), text, font=f_body)
    h = (bb[3]-bb[1]) + 30
    d.rounded_rectangle([x, y, x+w, y+h], radius=14, fill=fill)
    d.text((x+18, y+14), text, font=f_body, fill=ink)

bubble(60, 180, "Recipient: \"Sure — text me updates at this number.\"", w=560)
bubble(620, 285, "Kublai: \"You're all set to receive occasional\nupdates from Kurultai Labs. Reply HELP for info\nor STOP to opt out.\"", w=520)

d.text((48, 415), "Consent is collected in conversation (verbal/conversational opt-in):", font=f_body, fill=GREY)
for i, line in enumerate([
    "•  The recipient shares their number directly with the owner or the owner's AI assistant.",
    "•  They agree, in that same conversation, to receive updates at that number.",
    "•  Every first message confirms the subscription and shows STOP / HELP keywords.",
]):
    d.text((48, 450 + i*34), line, font=f_body, fill=INK)

d.line([(48, 585), (W-48, 585)], fill=LINE, width=2)

# STOP / HELP handling
d.text((48, 610), "Opt-out and help handling", font=f_head, fill=INK)
rows = [
    ("STOP, UNSUBSCRIBE, CANCEL", "Recipient is removed immediately; no further messages are sent."),
    ("HELP, INFO", "Reply explains who is sending and how to opt out."),
    ("START, YES, UNSTOP", "Re-enables messages only if the recipient asks again."),
]
for i, (kw, desc) in enumerate(rows):
    y = 655 + i*56
    d.rounded_rectangle([48, y, 390, y+44], radius=8, fill=(240, 243, 247))
    d.text((64, y+10), kw, font=f_mono, fill=BLUE)
    d.text((410, y+10), desc, font=f_body, fill=INK)

d.text((48, 845), "Kurultai Labs LLC · NC SOS 3291094 · kurult.ai · d@kurult.ai", font=f_body, fill=GREY)
from pathlib import Path

img.save(Path(__file__).resolve().parent.parent / 'frontend' / 'public' / 'twilio-optin.png')
