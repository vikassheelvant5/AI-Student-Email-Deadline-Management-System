# Dribbble Dashboard Design System — Component Guidelines & Semantic Token Reference

## 1. Overview

- **Product & Surface:** **StudentAI** (`AI_Student_Email_System`) built using the **Dribbble Dashboard** system (`https://dribbble.com/shots/26372656`), optimized for data visibility, progressive disclosure, and action-oriented academic/deadline intelligence.
- **When to use:** All dashboard metrics, inbox feeds, email analytics charts, deadline calendars, Kanban boards, reminders, study planners, placement eligibility trackers, and auth portals.
- **When not to use:** Do not place raw off-palette hex values outside CSS tokens, apply decorative drop shadows to data-dense tables/metric grids, or hide critical alert states behind hover-only interactions.
- **Known Component Surface Scope:** `Buttons (251) · Links (420) · Inputs (8) · Navigation (2) · Lists (10) · Forms (4) · Images (658)` mapped semantically across StudentAI's Flask/Jinja2 dashboard views.

---

## 2. Tokens and Foundations

All styles in [app/static/css/style.css](file:///c:/Users/admin/OneDrive/Desktop/AI_Student_Email_System/app/static/css/style.css) and JavaScript chart helpers in [app/static/js/main.js](file:///c:/Users/admin/OneDrive/Desktop/AI_Student_Email_System/app/static/js/main.js) reference **named semantic tokens** rather than raw color values:

| Semantic Token | Extracted Token | Hex Value | Dashboard Role |
|---|---|---|---|
| `--color-text-primary` | `color-1` | `#0D0C22` | Primary KPI metrics, headings, CTA fill (`#FFFFFF` text = `19.1:1`), accent badge ink |
| `--color-text-secondary` | `color-2` | `#727AC0` | Secondary chart emphasis, hover borders, priority bars |
| `--color-accent` | `color-3` | `#EA4C89` | Critical/Urgent highlights, keyboard `:focus-visible` ring, notification indicators |
| `--color-text-muted` | `color-4` | `#9890AC` | Subtle metadata / chart axis complement |
| `--color-text-subtle` | `color-5` | `#9E9EA7` | Input placeholder copy & muted metadata |
| `--color-text-light` | `color-6` | `#BEB9CA` | Disabled button/input text |
| `--color-border-subtle` | `color-7` | `#E7E7E9` | Default card, sidebar, table, and input borders |
| `--color-border-muted` | `color-8` | `#ECEBF0` | Hairline inner dividers and low-emphasis pill fills |
| `--color-surface-cyan` | `color-9` | `#C4F5FE` | Active status highlights, medium priority pills, today calendar cell (`15.7:1` with `color.text.primary`) |
| `--color-bg-canvas` | `color-10` | `#F3F3F6` | Primary application viewport background |
| `--color-bg-elevated` | `color-11` | `#F8F8FC` | Secondary container panels, hover fills, table headers, alternate surface studio mode |
| `--color-surface-card` | `color-12` | `#FFFFFF` | Card surfaces & inverse text on dark CTA controls |

### Typography, Spacing, Shapes, Elevation & Motion

- **Single Typeface Stack:** `'Mona Sans', sans-serif` — scale `9px`, `11px`, `13px` (default body), `16px`, `24px`; weights `400 · 500 · 600 · 700 · 800`; line heights `11px · 12px · 13px · 14px · 16px · 17px · 20px · 28px · 29px · 30px`.
- **Spacing Scale (4px base grid):** `0px, 4px, 5px, 6px, 8px, 10px, 12px, 14px, 16px, 18px, 19px, 24px, 32px, 36px, 40px, 72px, 260px` (`--space-17` sets fixed desktop sidebar width `260px`, `--space-16` sets header minimum height `72px`).
- **Pinned Border Radii:** `1e+07px` (pill buttons, badges, nav pills), `3px` (chat tails), `4px` (chart bars, checkboxes, inline code), `8px` (inputs, Kanban cards, logo badge), `12px` (cards, modals, alerts, 3D neural core viewport), `50%` (avatars, status pulse dot).
- **Elevation (`--shadow-sm`):** `rgba(123, 123, 198, 0.25) 0px 12px 20px 0px, rgba(0, 0, 0, 0.08) 0px 2px 3px 0px` applied selectively only to floating modals, dropdowns, and `.dribbble-hero-card` — omitted on data-dense metric tiles, data tables, and lists.
- **Motion:** Extracted cubic-bezier curves (`(0.32, 0, 0.59, 0.03)` snap navigation, `(0.34, 1.56, 0.64, 1)` spring hover transitions, `0.3s ease-in` / `0.65s cubic-bezier(0.87, 0, 0.13, 1)` opacity reveals).
- **Preserved 3D Neural Core:** [app/static/js/ai-brain-3d.js](file:///c:/Users/admin/OneDrive/Desktop/AI_Student_Email_System/app/static/js/ai-brain-3d.js) retains the interactive Three.js / Canvas 2D holographic neural brain stage inside `.ai-brain-wrapper`.

---

## 3. Anatomy & Variants

- **Navigation Shell:** Fixed `260px` sidebar (`.app-sidebar`) collapsing below `768px` to an accessible slide-in drawer with `.sidebar-backdrop`, paired with `72px`-min-height top action bar (`.app-header`).
- **Hero & Metrics Band:** `.dribbble-hero-card` presents action shortcuts alongside the 3D Neural Core viewport; dense `.metric-card` KPI widgets display counts immediately without hidden drawers or decorative drop shadows.
- **Data Views:** Responsive infinite-scroll email feeds (`gmail/inbox.html`, `emails/list.html`), Chart.js dashboard/analytics charts reading live tokens via `window.getDribbbleTokens()`, 4-column Kanban board (`tasks/index.html`), and FullCalendar deadline radar (`calendar/index.html`).

---

## 4. States & Interactions

| Component | Default | Hover | Focus-Visible | Active | Disabled / Empty / Error |
|---|---|---|---|---|---|
| **Buttons** | `--color-text-primary` or `--color-surface-card` + `--color-border-subtle` | `--color-text-secondary` or `--color-bg-elevated` | `2px solid --color-accent` outline (`2px` offset) | `--color-accent` pressed highlight | `--color-bg-elevated` + `--color-text-light` (`not-allowed`) |
| **Inputs & Selects** | `--color-surface-card` + `1px solid --color-border-subtle` | Border shifts to `--color-text-secondary` | `2px solid --color-accent` outline | Caret active | `--color-bg-elevated` + `--color-text-light` |
| **Nav Links** | `--color-text-primary` on transparent | `--color-bg-elevated` fill (`0.05s` snap) | `2px solid --color-accent` ring | `--color-text-primary` pill (`--color-text-inverse` ink) | Unconnected status badge visible immediately |
| **Data Lists / Feeds** | Crisp bordered surface (`--color-border-subtle`) | Border darkens to `--color-text-secondary` | Row links highlight with accent ring | Checked row triggers batch action button | Spinner during scroll load, retry CTA on fetch error, explicit empty state |

- **Edge Cases:** Long sender/subject lines truncate safely via `.text-truncate` without breaking grid alignment; appended infinite-scroll batches deduplicate `data-msg-id` / `data-email-id` cleanly via safe DOM `textContent`.

---

## 5. Accessibility

- **Contrast (WCAG 2.2 AA+):** `#0D0C22` ink on `#FFFFFF` (`19.1:1`), `#F3F3F6` (`17.2:1`), `#F8F8FC` (`18.1:1`), `#C4F5FE` (`15.7:1`), and `#EA4C89` (`5.30:1`) guarantees `>= 4.5:1` legibility. Light `#9E9EA7` / `#BEB9CA` tones are never used as normal readable body ink over white cards.
- **Keyboard & Screen Readers:** Full `Tab` / `Enter` / `Escape` navigation (`aria-label` landmarks on nav groups and icon buttons, `2px` `--color-accent` focus ring at `4.2:1+` contrast against light surfaces, `aria-live` status updates on scroll/sync).
- **Reduced Motion:** `@media (prefers-reduced-motion: reduce)` halts `.pulse-dot`, CSS transitions, reveal animations, and Three.js rotation frame loops.

---

## 6. Content Guidelines

- **Tone:** Data-forward, efficient, action-oriented labels over verbose copy (e.g., `"Emails Processed"`, `"On-Time Completion Rate"`, `"Import Selected"`).
- **Capitalization:** Sentence case across navigation, headings, form hints, and table headers; uppercase reserved strictly for acronyms (`RAG`, `AI`, `API`, `CSV`, `PKCE`, `OAuth`, `CGPA`).
- **Progressive Disclosure:** Surface priority badges, counts, and short summaries upfront; expand full email bodies, smart-reply drawers, and modal forms on demand.

---

## 7. Anti-Patterns & Definition of Done

### Anti-Patterns Avoided
- **Decorative Shadows on Dense Grids:** Adding heavy drop shadows on every metric/email/Kanban card creates visual noise; `--shadow-sm` stays isolated to floating overlays (`modals`, `dropdowns`) and the top `.dribbble-hero-card`.
- **Hardcoding Raw Hexes in JS/Templates:** Using `#EA4C89` literals in inline chart scripts drifts when tokens change; `window.getDribbbleTokens()` reads computed CSS tokens directly.
- **Unreadable Muted Ink on Light Cards:** Applying `#9E9EA7` (`2.67:1`) on `#FFFFFF` text fails WCAG contrast; secondary text uses `#0D0C22` opacity/weight hierarchy and `#727AC0` only where contrast-safe.

### Definition of Done
- [x] Default state renders cleanly across all 19 public & authenticated routes.
- [x] All states (`default`, `hover`, `focus-visible`, `active`, `disabled`, `loading`, `error`, `empty`) implemented and styled via named tokens.
- [x] Zero raw legacy hexes in `style.css`, `main.js`, and templates (while keeping Three.js 3D Neural Core unchanged as requested).
- [x] Keyboard navigation & high-contrast focus rings verified without pointer input.
- [x] Tested across mobile and desktop layouts.
- [x] Component guidelines & anti-patterns documented above.
