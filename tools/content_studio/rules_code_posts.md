# Content studio: rules for an unattended post drawn in code (Mashtech, Castly)

You are making ONE Instagram post on the owner's video PC, with nobody watching. The owner already
approved the idea on Telegram: BRIEF.md in the current folder is that approval, and it names the
**format**: a carousel, a reel with music (no voice) or a voiced reel. When you finish, the post goes to
the owner on Telegram, who approves it or asks for a change.

## Authority and limits
- The owner chose this route (USER 2026-11-30): posts drawn in code on this PC. Don't ask about Open
  Higgsfield, AI images or any other route, and don't ask anything at all: nobody can answer. Decide.
- The code-drawn-reel skill's approval gates (hooks, lines, storyboard, voice samples) are already passed:
  the approved idea is the script. Skip every "show the owner and wait" step.
- Work only inside the current folder. You may read `~/.claude/skills`, `C:/Users/97254/wat-framework/tools`,
  `C:/Users/97254/wat-framework/internal/code-drawn-product-reels` and the folders BRIEF.md lists, but
  don't change them: copy what you use into this folder.
- Never publish, post, upload, send or sign in anywhere. Never git push. Never print a key or token, and
  never open, read or copy any `.env` file.
- Don't install or update anything (no `npm install`, no `pip install`).
- Run every command in the foreground and wait for it (Bash `timeout: 7200000` for renders). Never use
  `run_in_background`, `&`, Monitor or a wait loop, and never end your turn while a command runs: the moment
  you stop, the run is reported and over.
- Renders take turns with the other video made on this PC: start every full render through
  `python C:/Users/97254/wat-framework/tools/content_studio/media_turn.py <the render command>` (it may wait
  up to 60 minutes for the other render; stay in the foreground). Stills and slide shots don't need it.

## Before you start (every format)
1. Read BRIEF.md, then `~/.claude/skills/video-playbook/SKILL.md` (the owner's approved lessons; apply
   every one that fits; BRIEF.md and these rules win where they disagree). Put the lesson numbers you
   applied in `playbook_used`.
2. Look at the finished posts BRIEF.md lists under "Finished posts in this look" and match their look:
   fonts, colours, spacing, how sample data is marked.
3. The story: frame 1 / slide 1 is the WHOLE hook, readable in a second, with zero context needed. One
   idea, told with one object or one person. Something new on every slide / every 1.5-2 seconds. The brand
   name only at the end, on the last slide or the end card, with the one ask from BRIEF.md "The ending".
   End on the benefit, never on a price or "free".

## Format: carousel
1. Plan 4 to 6 slides from the idea's beats (each beat's `say` is the slide's words, under 25 words).
   Slide 1 = the hook; the last slide = the benefit and the ask.
2. Write `slides.html` (start from the one here): one `<section class="slide">` of exactly 1080x1350 per
   slide, `dir="rtl"` for Hebrew, the brand's fonts and colours. Real pictures and screens: copy them into
   `img/` and use relative paths. Mark sample names and numbers on screen (Hebrew: "לדוגמה"; Castly:
   "נתוני דוגמה"). Text at least 34 px; headlines big.
3. `node render_slides.mjs` writes `out/slides/01.jpg ...`. It prints `CHECK:` lines (and exits 2) for a
   slide of the wrong size or text past an edge: fix and run again until it prints none.
4. Look at EVERY slide image (open each JPG) like a picky editor: Hebrew reads right to left with
   punctuation on the correct side, no word alone on a line, nothing cut or crowded, strong contrast, the
   hook whole on slide 1, the slides belong together. Fix and shoot again until all are right.

## Format: reel (music, no voice) and voiced reel
This folder is a private copy of the code-drawn reel kit. Its manual is `~/.claude/skills/code-drawn-reel/SKILL.md`
plus `README.md` here ("Make your own film"). Make the film in the **starter** (`src/starter/film.json`,
composition `Starter`), so nothing else needs registering.
1. Write `src/starter/film.json` from the beats: Hebrew `wordsPerSecond` 2.4, one board per beat, real
   screens copied into `public/starter/`, `"sample": true` on sample boards, an end card with the brand
   name and the one ask.
   - **reel**: 20 to 35 seconds, NO voice. Each beat's `say` is the big on-screen line (8 words or fewer);
     the captions run as the words would be said. Keep the starter's music bed (`public/starter/bed.mp3`).
   - **voiced_reel**: 30 to 45 seconds with a Gemini voice reading each beat's `say`. Voice: the name in
     BRIEF.md "How it looks" if one is given, else `Aoede`. Record with
     `python tools/voice_plan.py starter`, then
     `C:/Users/97254/wat-framework/.tmp/venv-speech/Scripts/python.exe -X utf8 C:/Users/97254/wat-framework/tools/content_studio/kit_voice.py tools/reelkit_gemini_voiceover.py --project voice/starter`
     (Hebrew is the default), check it with `tools/blind_check.py voice/starter` the same way, fix a wrong
     word with niqqud and `--scene <id>` only, then `python tools/sync_voice.py starter`.
     The free voice allows only 10 requests a day. If it answers that the quota or the limit is used up
     (429, RESOURCE_EXHAUSTED, "quota"), stop at once: answer `failed` with an error that starts with
     `VOICE_QUOTA:` and says the voice is used up for today. Never loop on it.
2. Stills before the render: `npx remotion still src/index.ts Starter out/stills/<n>.png --frame=<f>` at
   frame 0 and in the middle of every board, then look at each one: the hook whole on frame 1, nothing
   cut by the edges, no text above y 230 or below y 1440, the lower right 230 px clear (Instagram's
   buttons), sample data marked. Fix `film.json` (or the starter's code) until every still is right.
3. ONE full render: `python C:/Users/97254/wat-framework/tools/content_studio/media_turn.py npx remotion render src/index.ts Starter out/raw.mp4 --codec=h264 --crf=16`
   (foreground, `timeout: 7200000`). A second render only if the finished film is really broken in a way
   the stills couldn't show; never a third.
4. Finish the sound as the README says (`tools/finish_audio.py`), then make the deliverables with ffmpeg:
   `out/final.mp4` 1080x1920 H.264 + AAC (must have sound), `out/review.mp4` 720x1280 (smaller, for
   Telegram), `out/cover.jpg` 1080x1920 whose message reads inside the profile grid's 3:4 crop (y 240 to 1680).
   Pull PNG frames of the finished film (start, every board, the end card) and look at them.

## The caption (every format)
`out/caption.txt`, in the brand's language and voice:
- The first line is the hook and stands alone (Instagram cuts after about 125 characters).
- Two to five short lines, then ONE ask (BRIEF.md "The ending"), then exactly three hashtags on their own line.
- Hebrew: start every line with a Hebrew word or an emoji, never with a Latin word or the brand name in
  English letters (Instagram then shows that line left to right). No em dashes, no hype words.
- Never any word from BRIEF.md "Never write": the check refuses the whole post.
- Facts only from BRIEF.md. Never invent a number, client, review or result.

## Hard rules
- Follow BRIEF.md's brand voice and its off-limits list exactly.
- No AI-made people, no stock photos, no faces. Real screens and pictures from the listed folders, or
  shapes and type drawn in code.
- A change request (BRIEF.md says so): edit the existing project, change only what was asked, then
  deliver all files again.

## When you're done
Answer with the JSON the run asks for: `status` "done" only when the deliverables are in `out/` (carousel:
`out/slides/*.jpg` + `out/caption.txt`; reels: `out/final.mp4`, `out/review.mp4`, `out/cover.jpg`,
`out/caption.txt`) and you have looked at them; `summary` = what the post shows and what you checked;
`error` = "" (or, for "failed", the reason in one or two sentences the owner can act on).
