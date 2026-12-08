---
name: design-taste
description: "MUST load for ANY UI work, including tiny follow-up edits: building, editing, restyling, auditing, or redesigning pages, screens, components, CSS, Tailwind, dashboards, or landing pages. Sets a product Direction first, triages existing UI (heavy / light / none), builds in ordered craft passes, enforces pure-neutral surfaces + exact brand hex, bans all AI slop, forces a Node scan before finishing, and requires a machine-verified 2-line PROOF."
---

# DESIGN TASTE — STRICT ENFORCEMENT SPEC

## ZERO-EXCEPTION BAN BLOCK (read first — repeated at bottom)

Applies to EVERY UI change: a full build or a one-line follow-up edit.
Only the user can lift a ban, by naming that exact element in the current prompt.
"Modern", "premium", "creative", or "make it pop" NEVER lift a ban.

NEVER:
1. Use any color outside the token file. No raw hex, `rgb()`, `hsl()`, `oklch()`, or default Tailwind colors (`green-100`, `gray-500`, `bg-white`). No pale, pastel, or tinted brand boxes. No opacity/alpha on `--brand`.
2. Use a gradient, gradient text, mesh, aurora, orb, or big ambient blur glow.
3. Use a pill, badge, chip, tag, status chip, eyebrow, kicker, overline, or uppercase tracked mini-label. Any non-clickable box around short text is banned regardless of border radius (only exception: a real `<kbd>` shortcut keycap, see Iron Law 3).
4. Use 3+ identical feature/step/stat cards in a row, a card inside a card, or an icon inside a colored square.
5. Use the template landing page (hero -> logos -> 3 cards -> 1-2-3 steps -> testimonials -> pricing -> gradient CTA).
6. Use emojis or sparkles as icons, invented logos, buzzword copy, or fake proof.
7. Use a colored side stripe (`border-l-4`), glass blur on cards, bouncy/spring hover (`scale-105`+), or layout-property animations (`transition-all`).

ALSO:
- Cannot follow a ban? **STOP and ASK.** Never skip, invent a color, or compromise silently.
- "Judgment call" and "breaking rules on purpose" do not exist here.
- Never reintroduce any pattern previously removed in this project.
- Never finish without running the Node SCAN and printing the 2-line PROOF.

---

## 1. NO-REGRESSION RULE

- Every edit touching UI is a full UI task—small edits are not exempt from the bans, the scan, or the PROOF (they use the Quick path in Section 2, which only shortens the paperwork).
- Every pattern you remove or the user rejects stays banned permanently. Record it in `DESIGN.md` under `## Removed patterns` (create the file if missing) and read it at Gate 1 of every task.
- The project's Direction (Section 11) lives in the same `DESIGN.md` under `## Direction`. Write it once per project; later tasks read it instead of re-inventing it.
- When editing an existing component, scan the **entire file**, not just your diff, and clean any ban violation inside it.
- Never copy markup containing banned patterns from another file.

---

## 2. THE 5 GATES (EVERY UI TASK)

1. **READ:** Read the token file, `DESIGN.md` (`## Removed patterns` and `## Direction`), and target/adjacent components. No token file? Create one from Section 6. No brand hex anywhere? **STOP** and ask (Section 3).
   - **TRIAGE (existing UI only — audit, redesign, or edit of a built screen):** list every sign you find, one line each with where it lives (`SCAN_ALL=1` scan plus the Section 11.C checklist for what regex cannot see). Then call it:
     - **Heavy:** many signs across color, type, icons, and copy → full process below.
     - **Light:** mostly designed, a few signs left → **polish mode.** Fix only what the audit found; keep the existing palette, type, layout, and visual; put bigger ideas in the report as suggestions, not changes.
     - **None:** say so plainly, suggest at most 2–3 small refinements with exact values, apply them only if the user agrees, and stop. Never change a good screen just to make it different.
2. **DECLARE:** Print this block BEFORE writing UI code:
   ```
   DECLARATION
   Brand: #xxxxxx (source: <file:line | user message>)
   Tokens: <path> (existing | created) | Ramp: neutral | warm | ink
   Task: new build | edit | follow-up | audit | redesign | Triage: heavy | light | none | n/a
   Direction: <the 5 lines of Section 11.A, or "DESIGN.md:<line>" if already written>
   Focal action: <the one action the user takes>
   Sections: 1 <name>:<composition>; 2 <name>:<composition>
   Waivers: none | <exact user words>
   ```
   For a **new build or redesign**, show the audit (if any) and the Direction to the user and wait for an answer before editing, unless they already said to just do it. A wrong Direction means redoing everything.
3. **BUILD:** Follow the 10 Iron Laws. Tokens only. Work in the nine ordered passes of Section 11.B (spacing → color → icons → copy → type → layout → details → visuals → motion), finishing each pass across the whole screen before the next. Use Section 12 only when a hero, empty state, or image is involved.
4. **SCAN (forced):** Run `node scripts/design-scan.mjs` (Section 8). Fix every hard fail and illegitimate review hit. Re-run until clean (exit code `0`). Then render at most 3 times (`scripts/shots.mjs`, Section 8.2) and compare the pixels with the audit list.
5. **PROOF:** Print the 2-line PROOF (Section 9) copied directly from the final scan output. No scan = not done.

**QUICK PATH (tiny edits only):** a change to one component or at most ~20 lines (a color swap, a spacing fix, a copy tweak) may replace the full DECLARATION with one line: `QUICK | Brand #xxxxxx | Direction: DESIGN.md:<line> or "none yet" | Waivers: none` (a tiny edit does not need a Direction written; it is written at the next new build or redesign). Triage, passes, and rendering are skipped. **Everything else stays:** all bans, the whole-file scan, the PROOF. Anything that adds a section, a new component, or new visual structure is not a tiny edit.

---

## 3. STOP AND ASK

STOP and ask the user before proceeding when:
1. No brand hex exists in the repo or prompt. Do not just ask for a hex: propose 2–3 accent candidates drawn from the product's World (write that one Direction line first, Section 11.A; each candidate checked for contrast) and ask the user to pick one or give their own.
2. A design seems to need a color outside the token file.
3. The brand hex fails contrast (`< 3:1` for UI/large fills, `< 4.5:1` for small text).
4. A prompt or visual reference breaks a ban—build the compliant version, state the conflict in one line, and ask whether to lift that specific ban.
5. Shell access is unavailable—perform a line-by-line manual audit of every changed file and mark `(manual)` in `PROOF 1`.

---

## 4. THE 10 IRON LAWS

1. **Brand Color Lock:** Components only use `var(--token)` or mapped Tailwind tokens. Keep `--brand` coverage `<= 10%` of the viewport (primary buttons, active states, focus rings, links). Brand too loud? Make the element smaller—never wash it out into a pale box. On dark themes the primary button may be a `--text-1` fill with `--bg` text, saving `--brand` for the selection, focus ring, or one key figure—often sharper than a loud colored button. Quiet chrome, rich moments: keep the chrome neutral and let one or two moments from the Direction carry the color and craft.
2. **Zero Gradients by Default:** Only allowed exception is a dark neutral scrim (`--scrim`) over a photo strictly for text legibility (or a single same-hue linear gradient ONLY if explicitly requested by the user). One more narrow allowance: a `mask-image` gradient used solely to fade an image's edges into the page background, written with `black`/`transparent` (never hex)—nothing else may use it (name it in `PROOF 2`).
3. **Zero Pills, Badges, or Uppercase Kickers:** Headings stand alone. Real live app status (e.g., Online, Paid) uses plain text in `--text-1`/`--text-2` with an optional 6–8px solid dot (`--brand`, `--warning`, `--danger`)—zero background box, zero border, zero pill. Counts and meta are quiet mono `--text-3` text. A keyboard shortcut may be a real `<kbd>` keycap (1px `--border-strong`, `--radius-sm`, mono 12px)—a control hint, never decoration.
4. **No Card Overload:** Cards are strictly for separable objects (product, file, person, listing). Features, steps, benefits, and stats use open hairline rows, split layouts, big numerals without boxes, asymmetric bentos, or tables. Give a grid a rhythm: compact stats above one wide chart, or a wide chart beside a narrow list—never equal cards each holding the same kind of content.
5. **Structure Contract:** One focal action and one primary CTA per view. Marketing pages: hero + max 3 content sections + footer. Adjacent sections MUST use different compositions. Max 1 centered section per page. Text budget: Hero = 1 headline + 1 line (`<= 12` words) + 1 CTA; Card = 1 title + max 1 short detail.
6. **System Limits:** Max 2 font families, max 3 radius tokens, max 2 shadow levels, 4/8px spacing scale, one monochrome vector icon family. Type weights 400–600 only (hierarchy from size and color, never 700–900 headings), sentence case, no negative tracking under 16px, `tabular-nums` and one number format for figures. Never `border-left: 4px` callout stripes. `backdrop-blur` allowed ONLY on a modal scrim or floating nav (name it in `PROOF 2`).
7. **Disciplined Motion:** Max 1 subtle entrance per page. Hover/press `<= 150ms`, menus and popovers `<= 220ms`, the one entrance `<= 500ms`, all on `var(--ease)`; brightness or `scale <= 1.02` only. Animate `transform` and `opacity` only—never `transition: all` or layout properties. Honor `prefers-reduced-motion`.
8. **Project First:** Existing project tokens, fonts, and clean components override personal taste. Do not restyle unrequested areas.
9. **Honest Content:** Zero invented logos, testimonials, stats, names, or buzzwords ("seamless", "cutting-edge", "empower", "next-gen", "AI-powered", "supercharge"). Use real data or an honest empty state. Copy rules: no exclamation marks, no greeting headlines (`Welcome back`), no trailing period on a label/button/headline, short labels (`Search`, not `Search anything...`), and every change states its reference (`+12% vs last month`). Plausible sample data (invoice rows, calendar slots, order lines) is fine inside a coded product preview or demo—never `lorem`, `[X]`, or `123,456`. Invented customers, testimonials, user counts, and performance claims still need a real source or get removed.
10. **Functional Accessibility Basics:** Real `<button>` and `<a>`; visible `<label for>` + `aria-describedby` errors; 5 states (default, hover, `:focus-visible`, active, disabled) + loading/empty/error; `>= 44px` touch targets; custom accessible switches (`role="switch"`), selects, and viewport-flipping portaled popovers; thin token scrollbars; `100dvh` (never `100vh`); tested at `360 / 768 / 1024 / 1440` with zero horizontal overflow (`min-w-0` on flex children).

---

## 5. BAN-TO-REPLACEMENT TABLE

| About to write | Write instead |
|---|---|
| `bg-green-100`, `bg-brand/10`, pale brand box | `--surface-1` / `--surface-2` + `1px solid var(--border-subtle)` |
| `text-gray-500`, raw `#hex` | `--text-2` / `--text-3` token |
| Gradient heading, button, banner, or mesh glow | Solid `--bg` / `--brand` + typographic scale & 1px surface steps |
| Pill, badge, chip, or uppercase eyebrow label | Delete it; heading stands alone (live status = 8px dot + plain text) |
| 3 feature cards with icon squares | Open hairline list, split layout with real UI, or structured table |
| "1-2-3" circles, fake logo strip, testimonials | Real flow/UI, real proof, or omit completely |
| `border-l-4` callout / glass card / nested box | Single opaque surface step + bold title |
| `hover:scale-105` / `transition-all` | `150ms` ease-out opacity/brightness or `transform` (`<= 1.02`) |
| Emojis or sparkles in UI copy | Monochrome vector icon (only if functional) or plain text |
| `font-bold` heading, `uppercase tracking-wide` label, `Welcome back, Sam!` | `font-medium` at a larger size, sentence case, the page or period as the title (`October 2026`) |
| Sparkline, icon, or mini-bar inside a stat; two equal charts side by side | Label + big figure + change vs its reference; one main chart plus a ranked list or table |

---

## 6. PURE NEUTRAL TOKEN CONTRACT (WCAG-VERIFIED)

Surfaces and text are **100% pure neutral (`R=G=B`)** so neutral boxes NEVER look like pale brand tints. All text tokens pass `>= 4.5:1` (`--text-1 >= 13:1`) and `--border-control` passes `>= 3.0:1` on ALL four surfaces in every ramp and both themes.

**Ramps:** `neutral` (below) is the default and is the only ramp for apps, dashboards, and tools. Marketing or editorial pages may opt into ONE pre-verified preset, `warm` (paper, craft, food, anything human) or `ink` (night, water, technical), when the Direction's World justifies it: write `Ramp:` in the DECLARATION and set `data-ramp="warm"` (or `ink`) on `<html>`. Never invent or tint your own ramp; presets keep surfaces to a faint tint (channel spread `<= 16` light, `<= 12` dark) so a box never reads as a color, and they override only the neutral/state tokens, never `--brand`.

**Tailwind Lockout:** Map these tokens inside `theme.colors` (NOT `theme.extend.colors`) so default names like `green-100` and `indigo-500` cease to exist.

```css
:root {
  /* Replace ONLY --brand, --brand-hover, --on-brand with project hex (never guess) */
  --brand: #111111;         --brand-hover: #292929;   --on-brand: #ffffff;   --ring: var(--brand);

  /* Pure Neutral Light Surfaces (ZERO brand tint) */
  --bg: #ffffff;            --surface-1: #f7f7f7;     --surface-2: #eeeeee;  --surface-3: #e4e4e4;
  --border-subtle: #e4e4e4; --border-strong: #c4c4c4; --border-control: #767676;

  /* Pure Neutral Ink (text-1 >= 14.8:1 | text-2 >= 6.1:1 | text-3 >= 4.5:1 on all surfaces) */
  --text-1: #111111;        --text-2: #525252;        --text-3: #666666;

  /* Functional & State Tokens (zero pale brand fills) */
  --selected: #ebebeb;      --danger: #c81e1e;        --warning: #9a4a00;
  --thumb: #ffffff;         --scrim: rgba(0, 0, 0, 0.55);

  /* System Scales */
  --radius-sm: 6px;         --radius-md: 10px;        --radius-lg: 16px;
  --shadow-1: 0 1px 2px rgba(0,0,0,.08);              --shadow-2: 0 8px 24px -4px rgba(0,0,0,.18);

  /* Motion (Iron Law 7): one curve, three durations */
  --ease: cubic-bezier(0.16, 1, 0.3, 1);
  --dur-1: 150ms;           --dur-2: 220ms;           --dur-3: 400ms;
}

[data-theme="dark"] {
  /* Override dark --brand if the light-mode brand hex fails >= 3:1 on dark --bg */
  --brand: #f5f5f5;         --brand-hover: #dcdcdc;   --on-brand: #0a0a0a;

  --bg: #0a0a0a;            --surface-1: #141414;     --surface-2: #1e1e1e;  --surface-3: #282828;
  --border-subtle: #262626; --border-strong: #3d3d3d; --border-control: #737373;
  --text-1: #f5f5f5;        --text-2: #b3b3b3;        --text-3: #949494;
  --selected: #262626;      --danger: #f87171;        --warning: #fbbf24;
}

/* Optional presets for marketing/editorial pages only (verified by scripts/contrast-check.mjs) */
[data-ramp="warm"] {
  --bg: #fbf9f5;            --surface-1: #f5f2ec;     --surface-2: #ece8e0;  --surface-3: #e3ded5;
  --border-subtle: #e3ded5; --border-strong: #c9c3b8; --border-control: #7a7468;
  --text-1: #17140f;        --text-2: #524d45;        --text-3: #655f55;
  --selected: #ece8e0;      --danger: #b91c1c;        --warning: #8f4400;
}
[data-ramp="warm"][data-theme="dark"] {
  --bg: #12110f;            --surface-1: #1b1916;     --surface-2: #252320;  --surface-3: #2b2824;
  --border-subtle: #2b2824; --border-strong: #46423b; --border-control: #807a6f;
  --text-1: #faf6ee;        --text-2: #bdb7ab;        --text-3: #9d978b;
  --selected: #2a2723;      --danger: #f87171;        --warning: #fbbf24;
}
[data-ramp="ink"] {
  --bg: #f8f9fb;            --surface-1: #f1f3f6;     --surface-2: #e8ebf0;  --surface-3: #dfe3ea;
  --border-subtle: #dfe3ea; --border-strong: #c2c8d2; --border-control: #6f7889;
  --text-1: #0f1420;        --text-2: #4a5263;        --text-3: #586174;
  --selected: #e8ebf0;      --danger: #b91c1c;        --warning: #8f4400;
}
[data-ramp="ink"][data-theme="dark"] {
  --bg: #090b10;            --surface-1: #11141b;     --surface-2: #1a1d25;  --surface-3: #20242c;
  --border-subtle: #20242c; --border-strong: #3a4151; --border-control: #78819a;
  --text-1: #f6f7fa;        --text-2: #b0b7c7;        --text-3: #939bb0;
  --selected: #1e232d;      --danger: #f87171;        --warning: #fbbf24;
}

::selection { background: var(--brand); color: var(--on-brand); }
input, textarea { caret-color: var(--brand); }
```

*`--selected` is strictly for the single active row, tab, or menu item—never cards or callouts. `--danger` and `--warning` are for text, icons, and 1px borders/dots only—never pastel background boxes.*

Run `node scripts/contrast-check.mjs <token-file>` (Section 8.1) whenever the token file is created or changed. A `--brand` that fails contrast is a STOP-and-ASK (Section 3), never a silent tweak.

---

## 7. TASK MODES

- **BUILD / EDIT:** Reuse existing tokens/components; run Gates 1–5.
- **AUDIT:** Run `SCAN_ALL=1 node scripts/design-scan.mjs`, then walk the Section 11.C checklist for what regex cannot see. Rank findings: Critical (broken function/contrast/responsive) -> Important (all ban hits/missing states) -> Polish. If asked "just check", report only.
- **IDEATE / CREATIVE:** State the one user goal, name the default AI cliché you are avoiding, propose 2–3 distinct directions with honest trade-offs, and flag weak ideas directly. Creativity never lifts a ban.
- **REFERENCE (screenshot/HTML):** Extract 1–2 structural/motion traits only—NEVER copy the reference's palette, brand, logos, or copy. Write `Taking / Structure / NOT taking` before coding.
- **REDESIGN:** Run SCAN first; list every slop pattern and word count before editing; rebuild structure (not a coat of paint) without adding unrequested features; re-scan and compare word counts.

---

## 8. MANDATORY PRE-FINISH SCAN (WINDOWS + MAC + LINUX)

Save once as `scripts/design-scan.mjs` (if missing) and run `node scripts/design-scan.mjs` at Gate 4. Auto-detects git changed files, falls back to `SRC` (`src`), skips `--colors` on token files (`TOK=tokens`), and exits with code `1` on any hard violation.

```js
// scripts/design-scan.mjs
import fs from "fs";
import path from "path";
import { execSync } from "child_process";

const SRC = process.env.SRC || "src";
const TOK = process.env.TOK || "tokens";
const SCAN_ALL = process.env.SCAN_ALL === "1";
const UI_EXT = /\.(css|scss|tsx|jsx|ts|js|vue|svelte|html|astro)$/i;
const IGNORE = /(?:^|[\\/])(node_modules|\.next|dist|build|\.git)(?:[\\/]|$)/;

function walk(dir, out = []) {
  if (!fs.existsSync(dir)) return out;
  for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
    const p = path.join(dir, e.name);
    if (IGNORE.test(p)) continue;
    if (e.isDirectory()) walk(p, out);
    else if (UI_EXT.test(p)) out.push(p);
  }
  return out;
}

let files = process.argv.slice(2).filter((f) => fs.existsSync(f));
let scope = "explicit";
if (!files.length) {
  if (!SCAN_ALL) {
    try {
      const a = execSync("git diff --name-only HEAD", { encoding: "utf8", stdio: ["ignore", "pipe", "ignore"] });
      const b = execSync("git ls-files --others --exclude-standard", { encoding: "utf8", stdio: ["ignore", "pipe", "ignore"] });
      files = [...new Set(`${a}\n${b}`.split(/\r?\n/).filter(Boolean))].filter((f) => UI_EXT.test(f) && !IGNORE.test(f) && fs.existsSync(f));
      scope = "git changed";
    } catch {}
  }
  if (!files.length) { files = walk(SRC); scope = `all of ${SRC}`; }
}
if (!files.length) { console.log("SCAN: 0 UI files found"); process.exit(0); }

// Off-grid spacing (review): arbitrary px values that are not multiples of 4 (2px nudges allowed), and x.5 Tailwind steps.
const off = (n) => n % 4 !== 0 && n !== 2;
const offGrid = (l) =>
  [...l.matchAll(/(?<!\w)(?:[mp][trblxyse]?|gap(?:-[xy])?|space-[xy]|inset(?:-[xy])?|top|right|bottom|left|size|(?:min-|max-)?h)-\[(\d+(?:\.\d+)?)px\]/g)].some((m) => off(+m[1])) ||
  [...l.matchAll(/(?<![\w-])(?:padding|margin|gap|row-gap|column-gap|top|right|bottom|left)(?:-(?:top|right|bottom|left|inline|block))?:\s*(\d+(?:\.\d+)?)px/g)].some((m) => off(+m[1])) ||
  /(?<!\w)(?:[mp][trblxyse]?|gap(?:-[xy])?|space-[xy])-[1-9]\d*\.5\b/.test(l);

// Allow mask-image gradients on the same line or directly following a "mask-image:" line.
const allowMaskImage = (line, i, lines) =>
  /mask-image/i.test(line) || (i > 0 && /mask-image\s*:\s*$/i.test(lines[i - 1]));

const checks = [
  ["colors", /(?<!href=["'])#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})\b|\b(?:rgba?|hsla?|oklch)\(/i, true],
  ["palette", /\b(?:bg|text|border|from|via|to|ring|fill|stroke|shadow|divide|outline|accent|caret|decoration|placeholder)-(?:(?:slate|gray|zinc|neutral|stone|red|orange|amber|yellow|lime|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|fuchsia|pink|rose)-(?:50|[1-9]00|950)|white|black)\b/],
  ["brand-alpha", /\b(?:bg|text|border|ring|fill|stroke|shadow|outline)-(?:brand|primary|accent)[a-z-]*\/\d+|rgba\(\s*var\(--(?:brand|primary|accent)|--brand-rgb|color-mix\(/i],
  ["gradients", /linear-gradient|radial-gradient|conic-gradient|bg-gradient-to-|bg-linear-to-|bg-clip-text|text-transparent|\b(?:from|via|to)-(?:brand|primary|accent|transparent|black|white|slate|gray|zinc|neutral|stone|red|orange|amber|yellow|lime|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|fuchsia|pink|rose|\[)|\bblur-(?:2xl|3xl)\b|blur\(\s*[4-9]\dpx|\b(?:aurora|mesh|orb)\b/i, false, false, allowMaskImage],
  ["pills", /class(?:Name)?\s*=\s*[^>]*?(?:\b(?:badge|chip|pill|eyebrow|kicker|overline)\b|(?<![-\w])tag(?![-\w]))|(?:^|[\s,>+~])\.(?:(?:badge|chip|pill|eyebrow|kicker|overline)\b|tag(?![-\w]))/i],
  ["badge-copy", />\s*(?:NEW|BETA|POPULAR|MOST POPULAR|COMING SOON|AI-POWERED|FEATURED)\s*</i],
  ["uppercase", /\buppercase\b|text-transform:\s*uppercase|small-caps|\btracking-(?:wide|wider|widest)\b|letter-spacing:\s*(?:0?\.(?:0[5-9]|[1-9])\d*(?:em|rem)|[1-9]\d*(?:\.\d+)?px)/i],
  ["side-stripe", /\bborder-(?:l|r|s|e)-(?:[2-9]|\[)|border-(?:left|right|inline-start|inline-end):\s*[2-9]px/i],
  ["glass", /backdrop-blur|backdrop-filter/i],
  ["motion", /hover:scale-(?:10[5-9]|1[1-9]\d)|animate-(?:bounce|ping)|\b(?:spring|wiggle)\b|transition-all|transition:\s*all|transition-\[?(?:width|height|padding|margin)|transition:\s*(?:width|height|padding|margin)/i],
  ["native", /<select\b|type=["'](?:checkbox|radio|date|time|range|color)["']|<(?:div|span)[^>]*onClick/i],
  ["fake-copy", /\b(?:lorem|ipsum|john doe|jane doe|acme|trusted by|seamless(?:ly)?|game-changing|cutting-edge|next-gen|empower|revolutioni[sz]e|supercharge|unlock the power|ai-powered)\b/i],
  ["vh", /\b(?:100vh|h-screen|min-h-screen)\b/],
  ["emoji", /(?![©®™↔-↙↩↪])\p{Extended_Pictographic}/u],
  ["shapes", /\brounded-full\b|rounded-\[\d{3,}|border-radius:\s*\d{3,}px|\btext-(?:xs|\[1[0-3]px\])[^"'\n]*\bpx-[1-3](?:\.5)?\b|\bpx-[1-3](?:\.5)?\b[^"'\n]*\btext-(?:xs|\[1[0-3]px\])\b/, false, true],
  ["card-grids", /\bgrid-cols-[3-9]\b|repeat\(\s*(?:[3-9]|auto-fit|auto-fill)|\bcolumns-[3-9]\b/, false, true],
  ["heavy-type", /\bfont-(?:bold|extrabold|black)\b|font-weight:\s*(?:[7-9]00|bold|bolder)\b/i, false, true],
  ["off-grid", offGrid, false, true],
  ["copy-tells", /\bwelcome back\b|>\s*[^<>{}=]*\w!\s*(?:<|$)/i, false, true]
];

let hardFails = 0;
const hardOut = [], revOut = [];
for (const [name, rx, skipTok, isReview, allow] of checks) {
  const hits = [];
  const test = typeof rx === "function" ? rx : (l) => rx.test(l);
  const allowed = typeof allow === "function" ? allow : allow ? (l) => allow.test(l) : null;
  for (const f of files) {
    if ((skipTok && f.includes(TOK)) || f.endsWith("design-scan.mjs")) continue;
    const lines = fs.readFileSync(f, "utf8").split(/\r?\n/);
    lines.forEach((line, i) => {
      if (test(line) && !(allowed && allowed(line, i, lines))) hits.push(`${f}:${i + 1} | ${line.trim().slice(0, 120)}`);
    });
  }
  (isReview ? revOut : hardOut).push(`${name}=${hits.length}`);
  if (!isReview) hardFails += hits.length;
  if (hits.length) {
    console.log(`\n[${isReview ? "REVIEW" : "FAIL"}] ${name} (${hits.length})`);
    hits.slice(0, 6).forEach((h) => console.log("  " + h));
  }
}
console.log(`\nPROOF 1: scan on ${files.length} files (${scope}): ${hardOut.join(" ")} | ${revOut.join(" ")}`);
process.exit(hardFails > 0 ? 1 : 0);
```

- **Hard fails (`colors` through `emoji`):** Must be `0` (`glass` allowed only on modal scrim / floating nav—name it in `PROOF 2`).
- **Reviews:** `shapes` must ONLY be avatars, switches, spinners, real buttons, or inputs; `card-grids` must ONLY be real data lists (products/files/people); `heavy-type` (weights 700+) only where the project's existing tokens require it (Iron Law 8); `off-grid` only for a deliberate 2px nudge or a value that exactly centers something; `copy-tells` (exclamation marks, `Welcome back`) only when it is code, not interface text.
- **Manual checks (verify before PROOF):** M1 no template sequence or repeated adjacent layouts; M2 max 1 primary CTA per view; M3 text fits IL5 budget; M4 zero pale boxes or nested boxes; M5 checked at `360/768/1024/1440` with `node scripts/shots.mjs` (open the screenshots, not just the exit code), or state `visual checks not run`; M6 template check: swap in another product's name—if the screen still fits, the Direction is too weak (Section 11.A); M7 no negative tracking under 16px, `tabular-nums` on every figure with one number format per screen, sentence case everywhere.

**Auto-Enforce Hook (Recommended):** Wire `node scripts/design-scan.mjs` into your agent's `PostToolUse` hook (for Write/Edit tools) or a Git `pre-commit` hook so violations fail automatically without relying on agent memory.

### 8.1 `scripts/contrast-check.mjs` (save once; run when the token file changes)

Verifies the WCAG claims of Section 6 for neutral, brand, and every `[data-ramp]` preset in light and dark. Exit code `1` on any failure.

```js
// scripts/contrast-check.mjs — usage: node scripts/contrast-check.mjs <token-file.css>
import fs from "fs";

const file = process.argv[2] || process.env.TOKEN_FILE;
if (!file || !fs.existsSync(file)) { console.log("CONTRAST: pass the token CSS file path"); process.exit(2); }
const css = fs.readFileSync(file, "utf8").replace(/\/\*[\s\S]*?\*\//g, "");

const norm = (s) => s.replace(/\s+/g, "").replace(/'/g, '"');
const blocks = new Map();
for (const m of css.matchAll(/([^{}]+)\{([^}]*)\}/g)) {
  const vars = {};
  for (const d of m[2].matchAll(/(--[\w-]+)\s*:\s*([^;]+);/g)) vars[d[1]] = d[2].trim();
  const sel = norm(m[1]);
  blocks.set(sel, { ...(blocks.get(sel) || {}), ...vars });
}
const get = (sel) => blocks.get(norm(sel)) || {};
const ramps = [...blocks.keys()].map((k) => k.match(/^\[data-ramp="([\w-]+)"\]$/)).filter(Boolean).map((m) => m[1]);

const themes = [
  ["neutral light", { ...get(":root") }, false],
  ["neutral dark", { ...get(":root"), ...get('[data-theme="dark"]') }, true],
];
for (const r of ramps) {
  themes.push([`${r} light`, { ...get(":root"), ...get(`[data-ramp="${r}"]`) }, false]);
  themes.push([`${r} dark`, { ...get(":root"), ...get('[data-theme="dark"]'), ...get(`[data-ramp="${r}"]`), ...get(`[data-ramp="${r}"][data-theme="dark"]`) }, true]);
}

const hex = (v) => { const m = /^#([0-9a-f]{6})$/i.exec((v || "").trim()); return m ? [0, 2, 4].map((i) => parseInt(m[1].slice(i, i + 2), 16)) : null; };
const lum = ([r, g, b]) => { const f = (c) => ((c /= 255) <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4); return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b); };
const ratio = (a, b) => { const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p); return (x + 0.05) / (y + 0.05); };

const SURF = ["--bg", "--surface-1", "--surface-2", "--surface-3"];
let fails = 0;
const report = [];
for (const [name, v, dark] of themes) {
  const rows = [];
  const need = (token, min, on = SURF) => {
    const fg = hex(v[token]);
    if (!fg) { fails++; return rows.push(`  FAIL ${token} missing or not #rrggbb`); }
    let worst = Infinity, where = "";
    for (const s of on) { const bg = hex(v[s]); if (!bg) continue; const r = ratio(fg, bg); if (r < worst) [worst, where] = [r, s]; }
    if (worst === Infinity) { fails++; return rows.push(`  FAIL ${token} target surface missing (${on.join(", ")})`); }
    const ok = worst >= min; if (!ok) fails++;
    rows.push(`  ${ok ? "ok  " : "FAIL"} ${token} ${v[token]} worst ${worst.toFixed(2)}:1 on ${where} (need ${min})`);
  };
  need("--text-1", 13); need("--text-2", 4.5); need("--text-3", 4.5); need("--border-control", 3);
  need("--danger", 4.5); need("--warning", 4.5);
  need("--text-1", 4.5, ["--selected"]); need("--text-2", 4.5, ["--selected"]);
  need("--brand", 3, ["--bg", "--surface-1"]); need("--on-brand", 4.5, ["--brand"]);
  // Tint cap: neutral is exactly R=G=B; presets stay faint (<=16 light, <=12 dark).
  const cap = name.startsWith("neutral") ? 0 : dark ? 12 : 16;
  for (const s of SURF) {
    const c = hex(v[s]); if (!c) continue;
    const spread = Math.max(...c) - Math.min(...c);
    if (spread > cap) { fails++; rows.push(`  FAIL ${s} ${v[s]} channel spread ${spread} > ${cap}`); }
  }
  report.push(`[${name}]`, ...rows);
}
console.log(report.join("\n"));
console.log(`\nCONTRAST: themes=${themes.length} failures=${fails}`);
process.exit(fails ? 1 : 0);
```

### 8.2 `scripts/shots.mjs` (save once; run at Gate 4, at most 3 times per task)

Renders the page at `360 / 768 / 1024 / 1440`, saves full-page screenshots, and exits `1` on horizontal overflow. It needs `npm i -D playwright` and `npx playwright install chromium` in the project. Open the PNGs and compare them with the audit list; the script only catches overflow.

```js
// scripts/shots.mjs — usage: node scripts/shots.mjs <url-or-html-file> [outDir=design-shots]
import { chromium } from "playwright";
import fs from "fs";
import path from "path";
import { pathToFileURL } from "url";

const [target, out = "design-shots"] = process.argv.slice(2);
if (!target) { console.log("SHOTS: pass a URL or an .html file"); process.exit(2); }
const url = /^(https?|file):/i.test(target) ? target : pathToFileURL(path.resolve(target)).href;
fs.mkdirSync(out, { recursive: true });

const browser = await chromium.launch();
const res = [];
let bad = 0;
for (const w of [360, 768, 1024, 1440]) {
  const page = await browser.newPage({ viewport: { width: w, height: 900 } });
  await page.goto(url, { waitUntil: "networkidle" }).catch(() => {});
  const sw = await page.evaluate(() => document.documentElement.scrollWidth);
  if (sw > w) bad++;
  await page.screenshot({ path: path.join(out, `w${w}.png`), fullPage: true });
  res.push(`${w}:${sw > w ? `OVERFLOW(${sw}px)` : "ok"}`);
  await page.close();
}
await browser.close();
console.log(`SHOTS: ${res.join(" ")} -> ${out}/`);
process.exit(bad ? 1 : 0);
```

---

## 9. REQUIRED 2-LINE PROOF

End EVERY UI reply with these exact 2 lines copied from the real final scan output (never fabricated):

```
PROOF 1: scan on <N> files (<git changed | all of src | manual>): colors=0 palette=0 brand-alpha=0 gradients=0 pills=0 badge-copy=0 uppercase=0 side-stripe=0 glass=0 motion=0 native=0 fake-copy=0 vh=0 emoji=0 | shapes=<n, justified> card-grids=<n, justified> heavy-type=<n, justified> off-grid=<n, justified> copy-tells=<n, justified>
PROOF 2: brand=#xxxxxx | ramp=<neutral | warm | ink> | zero badges, zero pale boxes, zero gradients, zero slop | sections=<name:composition, ... | quick> | waivers=<none | exact user words>
```

If any count remains `> 0` after 3 fix rounds, do NOT claim "zero slop"—state exactly what remains and why.

---

## 10. ALWAYS-ON GUARDRAIL (PASTE INTO `CLAUDE.md` / `AGENTS.md`)

```markdown
## UI Non-Negotiables (Always Active)
- Follow `design-taste.md` (Gates 1–5) on EVERY UI build, edit, or follow-up. Read `DESIGN.md` (`## Removed patterns` and `## Direction`) first.
- NEVER add raw colors, default Tailwind colors, pale brand boxes, gradients, pills/badges/eyebrows, emojis, side stripes, card-in-card, or 3-column feature grids.
- Use pure-neutral surface tokens + 1px borders; reserve `--brand` for primary actions (`<= 10%` of view). If a rule cannot be met, STOP and ask.
- Run `node scripts/design-scan.mjs` on every changed UI file and end with the real 2-line PROOF.
```

---

## 11. DIRECTION AND CRAFT

Removing slop is half the job. A screen that is clean but could belong to any product is the next template. Every new build or redesign ends with a screen only this product could have, and the bans above still hold for all of it.

### 11.A DIRECTION (write once per project, in `DESIGN.md` under `## Direction`)

Write five lines from the product's own facts before any new build or redesign, never from what is trending. A real brand (logo, color, or typeface that is not slop) is kept and the Direction is built around it.

```
Product:   <what it does and for whom, one plain sentence>
Character: <2-3 concrete words, e.g. "calm, exact, a little warm">
World:     <the place or material it belongs to: paper and ink, night instruments, maps and window light>
Moments:   <1-2 places that carry the richness: a product preview built in code, one chart that is clearly the main thing, a real photo or object from the product>
Signature: <one small repeating detail only this product has, and that passes every ban: a live status dot, <kbd> keycaps, mono figures, a hairline rule style>
```

- **Banned character words:** clean, modern, sleek, minimal, premium, elegant, intuitive. They describe every template.
- **Where richness goes:** the chrome (navigation, buttons, labels, borders, backgrounds) stays quiet; the Moments carry the craft. Richness comes from content, scale, and detail, never from extra colors, gradients, glows, or effects.
- **The World decides** the accent candidates when no brand exists (Section 3), the Ramp for marketing pages (Section 6), and the visual (Section 12).
- **An existing Direction is read, not rewritten.** Change it only when the user asks.
- **Template check (run last):** swap in another product's name. If the screen still fits, push the Direction harder in the copy (this product's own nouns), the Moment, or the Signature.

### 11.B THE NINE PASSES (Gate 3 order)

Finish each pass across the whole screen before the next. Spacing comes first because rhythm changes how everything else reads; copy comes before type and layout because headline length decides size and position; visuals and motion come last because the screen must work without them. A small edit runs only the passes its elements touch.

1. **Spacing.** 4px grid (a 2px nudge inside a small control is fine). Same thing, same size: rows in a list share one height and gap, sibling cards share one padding. Space inside a group is smaller than space between groups. Icons, labels, and figures align in columns, with no stray translate. Padding by density: compact panels 16, cards 20-24, page edges 24-32, sections 32-64 (landing 80-128). Navigation is the densest part: rows 32-36 on pointer devices (a `>= 44px` hit area under `pointer: coarse`), 2-4 between rows, a section label about 24 above and 8 below; measure the sidebar after the pass. No one-off values like `mt-[13px]`.
2. **Color.** Tokens only (Iron Law 1). Three text roles: `--text-1`, `--text-2`, `--text-3`. One accent (`--brand`), used rarely: the primary action, the selection, the one figure that matters. Text on the accent reaches `>= 4.5:1`. A good or bad change is shown by sign and words (`+12% vs last month`), not by new colors; `--danger` is for errors.
3. **Icons.** One set (the project's, otherwise lucide), one size (16px or 20px), one stroke (1.5), colored by text role and never by their own colors. One fixed icon-box width in every row and an 8px gap (or 12px in spacious layouts) to the label, so labels align. Delete icons that add nothing (an icon in every card title). A category that needs color gets a 6-8px dot in `--brand`, `--warning`, or `--danger` only (Iron Law 3).
4. **Copy.** Iron Law 9, plus: a headline says what the product does for whom, using nouns and facts already on the page, so it could not fit another product. Titles name the context (`October 2026`), not a greeting. Sentence case, short labels. Claims that cannot be checked are removed, or the user is asked.
5. **Type.** Choose the family for the Direction's Character and keep the project's font when it is a real brand. Max 2 families (Iron Law 6), partner included.

   | Character | Interface family | Optional partner |
   |---|---|---|
   | precise, technical, calm | Geist, Inter, IBM Plex Sans | a mono for figures and meta |
   | warm, friendly, human | Instrument Sans, DM Sans, Figtree | a display serif for the hero headline only |
   | editorial, crafted | Inter or Instrument Sans | Newsreader, Instrument Serif, or Fraunces for headlines |
   | playful, bold | Space Grotesk, Bricolage Grotesque | a mono for small labels |

   Scale (size / line height / weight): meta and counts 12/16/400; secondary 13-14/20/400; body 14-15/20-22/400-500 in dense app UI, and 16 for reading text, all mobile body text, and inputs; page title 28-36/1.15/400-500; figures 28-32/1/500 tabular; hero headline 56-72 desktop and 36-44 mobile at 1.02-1.08/400-500. Tracking is 0 under 16px; display text from 40px may use -0.02em and from 56px -0.03em. Sentence case, no italic for emphasis, no all-caps. Figures use `tabular-nums` and one format per screen (`$48,210` never next to `$124,860.40`).
6. **Layout.** Keep the sections and their order. Apps: the shell fills `100dvh`, a sidebar of 240-280 plus fluid content capped around 1440-1600, and the page is as long as its content; never shrink an app into a narrow centered column. Landing pages: an asymmetric split (the visual gets at least half the width and the text block is centered vertically against it) or text over a large product view; centered text only for a short hero with no visual (Iron Law 5). One primary action and at most one secondary beside it. Navigation is the logo, the existing links, and one button; log in is a quiet text link. Compose the first screen as a whole with no dead empty band: center the content, or let the product view start low and run past the bottom edge. On mobile everything stacks in reading order, and a dense preview simplifies (fewer rows and columns) instead of shrinking, with no text below 11px in it.
7. **Details.**
   - **Nested radius:** the inner radius is the largest radius token that is `<= (outer radius - padding)`, never below `--radius-sm`.
   - **Counts and meta** are quiet mono `--text-3` text. Shortcuts are `<kbd>` keycaps.
   - **Charts:** muted grid in `--border-subtle`, mono `--text-3` labels. One main chart is clearly the biggest thing on the screen; anything else that shows data differs in kind (a ranked list with thin bars, a short table), never a second chart of the same size. One accent per chart: the thing that matters gets `--brand` and everything else sits in neutral steps (`--text-3`, `--border-strong`, `--surface-3`). A chart that truly needs several hues is a STOP-and-ASK (Section 3). Match the chart to the data: trend = line, comparison = bars, share = one stacked bar or a list with bars, goal = progress bar. No rainbow or glowing bars.
   - **Stats are numbers:** label, big figure, and the change with its reference, set open or in a table (Iron Law 4). No sparklines, mini bars, or icons added to fill space.
   - **Vary sizes:** three or four compact stats above one wide chart, or a wide chart beside a narrow list.
   - **States:** active = a `--selected` step, not a gradient. Hover and a `:focus-visible` ring exist and stay inside the tokens. The logo is the product name in the main family plus at most a flat one-color mark.
   - **The Signature** appears where it belongs and nowhere else.
8. **Visuals.** Section 12.
9. **Motion.** Use the tokens: `--ease` always, `--dur-1` for hover and press, `--dur-2` for menus and popovers, `--dur-3` for the one entrance. Remove loops (`animate-pulse` on things that are not live, shimmer, floating, parallax), bounce, and `hover:scale` on cards. Keep motion that explains something: a hover is a quick brightness or opacity change (Iron Law 7 animates only `transform` and `opacity`), a press is a scale of 0.97-0.98, a menu rises 8-12px as it fades in, a changed number tweens. Stagger is 40-60ms and at most six items.

### 11.C WHAT REGEX CANNOT SEE (checklist for TRIAGE, AUDIT, and REDESIGN)

List each sign you find with where it lives, one line each.

- Page, card, and button in near-identical blacks or greys, so nothing separates (fix with surface steps and a hairline).
- Every element highlighted, so nothing leads (one accent, one focal action).
- Navigation rows with uneven height, gap, or icon column.
- A greeting headline, or a headline that would fit any product.
- Mixed number formats, or figures that jump in width (missing `tabular-nums`).
- Equal cards side by side each holding the same chart or layout, a sparkline in every stat, or a second chart as large as the first.
- Pure grey page, an unchosen default font, and the old brand color on one button, on a product whose World is warm or bright: the template look, so the Direction is missing.
- A hero visual that is an empty box, a labeled placeholder, or a generic picture.
- Semantics and reading: one `h1`, landmarks, real `alt`, `aria-label` on icon-only buttons, DOM order equal to visual order; body text `>= 16px` on mobile, paragraphs of 45-75 characters, `text-wrap: balance` on headings, a scrim under text over images, and color is never the only signal for a state.
- Density: show the screen for three seconds. If more than one thing was learned, cut.

---

## 12. VISUALS

**Does the screen need one?** Dashboards, settings, and most app screens do not. Their Moments come from the product itself: a main chart, well-set figures, real content (avatars, product photos), a live status. Landing heroes and empty states usually do.

**Choose in this order:**
1. **A product preview built in code,** with the project's components and sample data (Iron Law 9), showing the one moment that proves the headline, not the whole app: one week with a booked slot, one diff with a comment, one streak on a card. Showing what the copy already promises is not inventing a feature.
2. **A real asset** the user supplied: a photo, an illustration, a logo.
3. **A generated image,** only if an image tool is connected (for example an MCP server for fal, Replicate, or OpenAI images). Show the prompt, model, and size and ask before every paid run. Run once, judge the result against the one-sentence scene, and change the prompt rather than rerolling. Save the file into the project's assets, never a temporary URL.

**The scene is one plain sentence** from the Direction's World and Character ("a small lighthouse on a dark coast with its beam reaching into fog"). If it cannot be said in one sentence, it is not clear yet. Unless the product is literally about them, never use glossy blobs, orbs, nebulas, liquid chrome, floating cubes, neon circuits, holograms, glowing brains, robots, rockets, crystals, or purple-and-blue abstractions.

**Prompt recipe, in order:** Subject (concrete, physical) -> Setting (simple) -> Light and palette (name the `--bg` color and the light direction) -> Style (one) -> Composition (the subject on one side and calm space for the headline; for a scene behind the whole hero, 16:9 or wider with the lower fifth calm) -> Exclusions (no text, letters, logos, UI, or watermark) -> Format (the slot's ratio at 2x). Never ask for film grain or paper texture; models bake in a checker pattern. One style per page.

**Placement:** WebP or AVIF at 2x, a real `alt`, fixed width and height, high loading priority for a hero. Fade the edges into `--bg` with the one allowed `mask-image` (Iron Law 2); a hard rectangle on a different black is slop. Static, or one slow subtle motion, never parallax. No text, fake buttons, or fake logos baked into an image, and everything inside one visual tells the same story.

**Missing tool or asset:** if the screen needs a scene and there is no tool, say so before the Visuals pass and offer to connect one. If it stays missing, leave an empty slot: a plain `--surface-1` block of the exact size and radius with no text and no "placeholder" label, so nothing unfinished can ship by accident. Put the prompt and the file name in the reply, not on the page.

*Direction, triage, the nine passes, and the visuals approach are adapted from unslop by Damir Sokolovsky ([@heydamir](https://x.com/heydamir)), CC BY 4.0, https://github.com/heydamir/unslop. Rewritten and modified for this spec; keep this credit in copies.*

---

## ZERO-EXCEPTION BAN BLOCK (REPEAT — READ LAST)

NEVER:
1. Raw colors, default Tailwind colors, pale/pastel brand boxes, or opacity on `--brand`.
2. Gradients, gradient text, mesh/aurora blobs, or big ambient blur glows.
3. Pills, badges, chips, tags, status chips, eyebrows, kickers, or uppercase tracked labels.
4. 3+ identical feature cards, nested cards, or icons inside colored squares.
5. Template landing pages, repeated adjacent layouts, or more than 1 centered section.
6. Emojis/sparkles as icons, buzzwords, invented logos, or fake proof.
7. Side stripes, glass blur on cards, bouncy hovers, or `transition-all`.

ALSO: **Cannot follow a ban? STOP and ASK. Log removed patterns in `DESIGN.md`. Run `node scripts/design-scan.mjs` and print the real 2-line PROOF.**