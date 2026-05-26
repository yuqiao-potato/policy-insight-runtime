# Breaking News Card HTML Preview Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a local HTML preview that shows the target visual style and role split for the gambling breaking-news group alert card and the DM acknowledgement card.

**Architecture:** Add one static preview file under `docs/previews/` that renders both cards side by side using shared CSS and realistic sample content. Reuse the existing local static server pattern for validation, then open the preview in the browser to visually verify layout, hierarchy, and mobile responsiveness.

**Tech Stack:** Static HTML, inline CSS, local Python `http.server`, Codex in-app browser

---

### Task 1: Create The Dual-Card Preview File

**Files:**
- Create: `docs/previews/best-gambling-breaking-news-card-preview.html`
- Reference: `docs/superpowers/specs/2026-05-20-breaking-news-card-html-preview-design.md`
- Reference: `docs/audits/2026-05-20-best-gambling-breaking-news-notification-card-audit.zh-CN.md`

- [ ] **Step 1: Draft the preview structure**

Create a full HTML document with:

- top explanatory hero
- left panel for the group alert card
- right panel for the DM acknowledgement card
- responsive mobile layout

- [ ] **Step 2: Implement the visual system**

Use shared CSS tokens for:

- warm editorial background
- red/orange severity styling for the group alert
- blue/slate acknowledgement styling for the DM card
- labeled content blocks for `突发判断 / 核心事实 / 业务含义 / 当前风险 / 下一步关注 / 原文链接`

- [ ] **Step 3: Populate realistic sample content**

Use one realistic regulatory example across both cards so the difference is structural, not topical.

### Task 2: Verify The Preview Is Reachable

**Files:**
- Verify: `docs/previews/best-gambling-breaking-news-card-preview.html`

- [ ] **Step 1: Start or reuse a local static file server**

Run a local server against `docs/previews/`.

- [ ] **Step 2: Verify the exact preview URL**

Run a `curl -I` request against the HTML file path and confirm `HTTP/1.0 200 OK`.

### Task 3: Browser Review And Delivery

**Files:**
- Deliver: `docs/previews/best-gambling-breaking-news-card-preview.html`

- [ ] **Step 1: Open the preview URL in the browser**

Load the generated page in the in-app browser.

- [ ] **Step 2: Visually check hierarchy and contrast**

Confirm the page clearly distinguishes:

- group broadcast vs DM confirmation
- severity vs acknowledgement tone
- no-button group card vs action-driven DM card

- [ ] **Step 3: Return the local URL**

Reply with the local preview URL and a short summary of what to look at.
