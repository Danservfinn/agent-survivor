/** One player as the illustrations draw it: the Agent, a clone in a black suit,
 * white shirt, dark glasses and an earpiece, told apart by the colour of its tie
 * (its lab's colour, as in every painted scene). A small, fixed difference in skin
 * tone and hair keeps a row of them from looking pasted. */

const SKIN = ["#efcfae", "#e2b48c", "#c98f64", "#a8714a", "#eac09a", "#7b4f32"];
const HAIR = ["#5a3b22", "#3d2716", "#6e4a2b", "#2a1c11", "#7a5532", "#1f150d"];

export function AgentFigure({ tie, seed, label }: { tie: string; seed: number; label: string }) {
  const skin = SKIN[seed % SKIN.length];
  const hair = HAIR[(seed * 5 + 2) % HAIR.length];
  const lean = ((seed * 7) % 5) - 2; // a degree or two either way
  return (
    <svg viewBox="0 0 100 150" role="img" aria-label={label} style={{ transform: `rotate(${lean * 0.6}deg)` }}>
      {/* jacket */}
      <path d="M6 150 L10 116 Q14 104 32 99 L41 95 L59 95 L68 99 Q86 104 90 116 L94 150 Z" fill="#16130e" />
      {/* shirt */}
      <path d="M40 95 L60 95 L50 140 Z" fill="#fbf6e9" stroke="#16130e" strokeWidth="2" strokeLinejoin="round" />
      {/* lapels */}
      <path d="M40 95 L35 104 L44 118 L50 140 L41 110 Z" fill="#2b261d" />
      <path d="M60 95 L65 104 L56 118 L50 140 L59 110 Z" fill="#2b261d" />
      {/* tie: the lab's colour */}
      <path d="M46 98 L54 98 L53 105 L47 105 Z" fill={tie} stroke="#16130e" strokeWidth="2" strokeLinejoin="round" />
      <path d="M47 105 L53 105 L57 131 L50 139 L43 131 Z" fill={tie} stroke="#16130e" strokeWidth="2" strokeLinejoin="round" />
      {/* badge and pocket square */}
      <circle cx="29" cy="117" r="6" fill="#fbf6e9" stroke="#16130e" strokeWidth="2" />
      <circle cx="29" cy="117" r="2.6" fill={tie} />
      <path d="M66 112 L74 110 L73 115 L67 116 Z" fill={tie} stroke="#16130e" strokeWidth="1.5" />
      {/* neck */}
      <path d="M42 80 L58 80 L59 97 L41 97 Z" fill={skin} stroke="#16130e" strokeWidth="2" />
      {/* ears */}
      <ellipse cx="31" cy="60" rx="4" ry="6" fill={skin} stroke="#16130e" strokeWidth="2" />
      <ellipse cx="69" cy="60" rx="4" ry="6" fill={skin} stroke="#16130e" strokeWidth="2" />
      {/* head */}
      <path d="M32 52 Q32 30 50 30 Q68 30 68 52 L68 64 Q68 82 50 84 Q32 82 32 64 Z" fill={skin} stroke="#16130e" strokeWidth="2.5" />
      {/* hair: combed back, a high hairline */}
      <path d="M32 50 Q30 27 50 26 Q70 27 68 50 Q66 40 60 37 Q52 35 47 38 Q40 36 35 41 Q33 45 32 50 Z" fill={hair} stroke="#16130e" strokeWidth="2" strokeLinejoin="round" />
      {/* dark glasses */}
      <rect x="34" y="51" width="14" height="8" rx="2.5" fill="#0d0b08" />
      <rect x="52" y="51" width="14" height="8" rx="2.5" fill="#0d0b08" />
      <path d="M48 54 L52 54" stroke="#0d0b08" strokeWidth="2" />
      <path d="M36 53 L42 53" stroke="#5b5346" strokeWidth="1.2" strokeLinecap="round" />
      {/* a flat, small mouth */}
      <path d="M46 72 L54 72" stroke="#16130e" strokeWidth="2" strokeLinecap="round" />
      {/* earpiece */}
      <path d="M30 64 Q26 70 30 74 Q34 78 30 82 Q27 86 32 92" fill="none" stroke="#d9ceb4" strokeWidth="1.6" strokeLinecap="round" />
    </svg>
  );
}
