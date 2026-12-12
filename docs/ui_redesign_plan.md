# RehabNet UI redesign - plan

## Goal
An enterprise-grade clinical product: sleek, calm, dense where clinicians scan data, simple where patients exercise.
No generic "AI app" look (centered cards floating on grey, gradients, emoji, oversized rounded buttons). It should
look like serious clinical software (Linear / Stripe dashboard / Epic-modernised) and stay fast: plain JS, no build
step, no external fonts or CDNs (works offline; patient video never leaves the device).

## Design language
* **Structure over decoration.** An app shell with a fixed left sidebar (navigation, user at the bottom) and a page
  header (title, breadcrumbs, primary action). Content sits in bordered panels on a near-white canvas; shadows only
  for things that float (menus, drawers, modals, toasts).
* **Colour.** Neutral slate greys for 90 % of the UI; one accent (clinical teal) for primary actions, selection
  and focus; semantic colours only for meaning (green good, amber needs attention, red problem). Scores keep the
  same three bands everywhere.
* **Type.** System UI stack (Segoe UI Variable on Windows, SF on Mac, Inter if installed); 14 px base for data,
  13 px tables, 24 px page titles, tabular numbers for all figures; sentence case; small uppercase labels only for
  table headers and stat captions.
* **Spacing.** 4 px grid; consistent 16 / 24 px panel padding; 8 px radius (6 px controls, 999 px only for badges).
* **Icons.** A small inline SVG line-icon set (1.75 px stroke) - no icon font, no emoji.
* **Motion.** 120-180 ms fades/slides for menus, drawers, toasts; respects reduced-motion.
* **Accessibility.** Visible focus rings, AA contrast, labelled controls, keyboard-usable menus/tabs/drawers.

## Components (style.css design system + ui.js helpers)
Buttons (primary / secondary / ghost / danger; sm / md / lg; icon buttons), inputs with label + help + error,
select, textarea, checkbox, radio cards, segmented control, tabs, badges + status dots, score chips, avatars with
initials, stat tiles with trend delta, sparkline, progress bar + ring, data table (sticky header, hover, empty
state), panel with header/actions, key-value list, stepper, alert (info / warning / error), empty states, skeleton
loading, toast, modal, side drawer, dropdown menu.

## Screens
**Sign in** - split layout: product panel (what RehabNet does, security facts) + sign-in form with two-factor step.

**Doctor**
* *Overview (new home)* - KPIs: active patients, sessions this week, average adherence, average score (with change
  vs last week); "Needs attention" list (low adherence, falling scores, no session for 7 days); recent sessions feed.
* *Patients* - searchable, sortable table: avatar, name, condition, program size, adherence bar, score trend
  sparkline, last session; "New patient" opens a modal; row opens the patient.
* *Patient* - header (avatar, details, actions: report, reset password); tabs Overview / Program / Sessions /
  Baselines. Program shows prescribed exercises as rows with status, and "Prescribe exercise" opens a side drawer with
  exercise picker + demo preview.
* *Session* - KPI strip, per-repetition chart, joint-angle chart, repetitions table with feedback (and judgement
  buttons for custom exercises), personal baseline panel.
* *Exercise library* - filter tabs (All / Built-in / My exercises / Shared) + search; exercise cards with demo,
  status, body region; built-in "Try it".
* *Create exercise* - a stepper: 1 Details -> 2 Record -> 3 Review -> 4 Build & check -> 5 Publish, with the exercise
  editor showing where it is in that flow; recording page with a recording HUD.
* *Account* - password and two-factor in panels.

**Patient**
* *Today* - greeting, "today's plan" with big start buttons per exercise, weekly progress ring, last result.
* *Live session* - immersive dark stage with HUD (count / target, movement gauge, last feedback), side panel with the
  rep timeline; clear setup checklist before starting; summary screen after.
* *My progress* - score chart, per-exercise trend tiles, report download.

## Build order
1. Design system (style.css) + icons + app shell (sidebar, header, breadcrumbs, user menu, toasts, drawer).
2. Doctor: overview, patients, patient, session, account. 3. Library + custom exercise flow + recording.
4. Patient: today, live session, progress. 5. Check every screen at desktop and narrow widths in the browser.

All existing behaviour, routes, element IDs used by the logic and API calls stay as they are - this is a visual
and interaction redesign, not a rewrite of the logic.
