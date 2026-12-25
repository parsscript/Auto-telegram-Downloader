import asyncio, hashlib, os, re
from pathlib import Path
from playwright.async_api import async_playwright

BASE = Path(__file__).resolve().parent
TEMP = BASE / "_temp"
PROFILE = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "FruedCollector" / "ChromeProfile"
TYPES = {
    "pdf": {".pdf"},
    "img": {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"},
    "gp": {".gp", ".gp3", ".gp4", ".gp5", ".gpx"},
    "zip": {".zip", ".rar", ".7z"},
    "audio": {".mp3", ".wav", ".ogg", ".flac", ".m4a"},
    "video": {".mp4", ".mkv", ".mov", ".avi"},
}
ITEMS = ".search-super-content-files .document"
# اطلاعات فایل‌هایی که Telegram Web در تب Files نشان می‌دهد
READ = """els => els.map(e => ({id: e.dataset.docId, name: (e.doc && e.doc.file_name) || '',
    size: (e.doc && Number(e.doc.size)) || 0}))"""


def ask():
    channel = ""
    while not channel:
        channel = input("Channel ID or link (e.g. @mychannel): ").strip()
    channel = re.sub(r"^(https?://)?t\.me/", "", channel).strip("/").lstrip("@")

    exts = set()
    while not exts:
        answer = input(f"File type ({', '.join(TYPES)} or any extension, comma separated): ")
        for t in re.split(r"[,،\s]+", answer.lower()):
            if t:
                exts |= TYPES.get(t, {"." + t.lstrip(".")})

    while True:
        count = input("How many files? (empty = all): ").strip()
        if not count:
            return channel, exts, None
        if count.isdecimal() and int(count) > 0:
            return channel, exts, int(count)


def norm(name):
    name = name.lower().replace("ي", "ی").replace("ك", "ک")
    name = re.sub(r"@\w+", "", name)
    name = re.sub(r"\(\d+\)(?=\.\w+$)", "", name)
    return re.sub(r"[\s_\-\u200c]+", "", name)


def sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


async def main():
    channel, exts, limit = ask()
    url = f"https://web.telegram.org/k/#@{channel}"
    out = BASE / "Downloads" / re.sub(r"[^\w\-]", "_", channel)
    out.mkdir(parents=True, exist_ok=True)
    TEMP.mkdir(exist_ok=True)

    names, sizes = set(), {}
    for p in out.rglob("*"):
        if p.suffix.lower() in exts and p.is_file():
            size = p.stat().st_size
            names.add((norm(p.name), size))
            sizes.setdefault(size, []).append(p)

    new = dup = failed = 0
    seen = set()

    async with async_playwright() as p:
        context = await p.chromium.launch_persistent_context(
            user_data_dir=str(PROFILE), channel="chrome", headless=False,
            chromium_sandbox=True, accept_downloads=True, no_viewport=True,
            args=["--start-maximized"])
        # نمایشگر PDF داخلی خاموش می‌شود تا PDF هم مستقیم دانلود شود
        await context.add_init_script("AbortSignal.any = undefined;")
        page = context.pages[0] if context.pages else await context.new_page()
        await page.goto(url, wait_until="domcontentloaded", timeout=60000)

        print("Waiting for Telegram... (log in if the login page appears)")
        await page.wait_for_selector(".chatlist", timeout=0)
        await page.goto("about:blank")
        await page.goto(url, wait_until="domcontentloaded", timeout=60000)
        try:
            await page.locator(".chat-info .person >> visible=true").first.click(timeout=60000)
            tab = page.locator(".menu-horizontal-div-item").filter(
                has_text=re.compile("Files|فایل"))
            await tab.first.click(timeout=30000)
            await page.locator(ITEMS).first.wait_for(timeout=60000)
        except Exception:
            print("\nCould not open the Files tab. Click the channel name and open the Files tab.")
            input("Then press Enter here...")

        idle = 0
        while idle < 8 and (limit is None or new < limit):
            items = await page.eval_on_selector_all(ITEMS, READ)
            fresh = [i for i in items if i["id"] not in seen]
            idle = 0 if fresh else idle + 1

            for item in fresh:
                if limit is not None and new >= limit:
                    break
                seen.add(item["id"])
                name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", item["name"])
                ext = Path(name).suffix.lower()
                size = item["size"]
                if ext not in exts:
                    continue
                if (norm(name), size) in names:
                    dup += 1
                    continue

                temp = TEMP / f"{item['id']}{ext}"
                try:
                    print("Downloading:", name)
                    icon = page.locator(f'{ITEMS}[data-doc-id="{item["id"]}"] .document-ico').first
                    async with page.expect_download(timeout=120000) as info:
                        await icon.click()
                    download = await info.value
                    await download.save_as(temp)
                    digest = sha(temp)
                    if any(sha(old) == digest for old in sizes.get(temp.stat().st_size, [])):
                        temp.unlink()
                        dup += 1
                        continue
                    target = out / name
                    if target.exists():
                        target = out / f"{Path(name).stem}_{item['id']}{ext}"
                    temp.replace(target)
                    names.add((norm(name), size))
                    sizes.setdefault(target.stat().st_size, []).append(target)
                    new += 1
                    await page.wait_for_timeout(1500)  # فاصله تا تلگرام محدود نکند
                except Exception as exc:
                    failed += 1
                    print("Error:", name, str(exc).splitlines()[0])

            if await page.locator(ITEMS).count():
                await page.locator(ITEMS).last.scroll_into_view_if_needed()
            await page.wait_for_timeout(2000)

        print(f"\nSeen: {len(seen)} | New: {new} | Duplicate: {dup} | Errors: {failed}")
        print("Files saved in:", out)
        input("Press Enter to close...")
        await context.close()


asyncio.run(main())
