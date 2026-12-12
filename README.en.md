# Promilia Sweep Radar

[한국어](README.md) | **English** | [简体中文](README.zh-CN.md) | [日本語](README.ja.md)

An unofficial helper for **Azur Promilia (PC)** that guides you along a route so you **don't miss any special Kibo** (shiny / variant / starlight).
While you ride a mount, the game periodically scans nearby for special Kibo. This radar shows a **path that passes every Kibo habitat** within that scan range.

![Radar screenshot](docs/screenshot.png)

## What you need

- A **Windows 10 / 11** PC (macOS is not supported → [why](#macos))
- The **PC version** of Azur Promilia, screen ratio **16:9**
- The game in **borderless windowed** mode on your **primary monitor** (the minimap must be visible)

## How to use (3 steps)

1. Download `PromiliaSweepRadar-v….zip` from [**Releases**](../../releases/latest) and **extract it**.
2. Run **`PromiliaSweepRadar.exe`** in the folder.
   - If a blue "Windows protected your PC" window appears, click **More info → Run anyway** (the program is not code-signed).
3. The first time only, enter your **mount speed value** — the number shown in the game's mount info (e.g. `720`, `800`).
   The maps download automatically (about 30 seconds).

Now **ride your mount** in the game and follow the **yellow line** on the radar.

> The program's screen is in Korean. Key labels: `다음` = next, `남은 서식지` = habitats left, `지점 건너뛰기` = skip station, `⚙ 메뉴` = menu, `빈틈 주의` = gap warning (moving too fast).

## Reading the screen

| Mark | Meaning |
|---|---|
| Yellow line / numbered circles | Suggested route / stations (just guides, you don't have to touch them) |
| Cyan dashed line / diamond | Leg after a teleport / teleport point |
| Yellow dashed arrow | Direction to the next station (when it is off screen) |
| **Green dot** | Habitat not checked yet (larger = current target) |
| Grey dot | Habitat checked |
| Orange dot | Habitat skipped |
| Hollow green ring | Optional habitat (too far for the main route; counts if you pass by) |
| White arrow | You and the direction you face |
| Kibo icon | Special Kibo spotted on your minimap today |

- Bottom line: `다음 #number · distance · 남은 서식지 count`
- **When the green dots turn grey, the radar moves to the next station by itself.**
- Hard-to-reach spot? Press **지점 건너뛰기 (skip station)**. Progress resets daily at **05:00 KST**.

## FAQ

- **It keeps saying "미니맵 없음" (no minimap)** → check borderless windowed mode, 16:9 resolution, the game on the primary monitor, and that nothing covers the minimap.
- **Changed mount** → **⚙ 메뉴 → 탈것 속도 변경** (change mount speed)
- **How long did my ride take?** → **⚙ 메뉴 → 이번 주행 요약** (ride summary: riding time, distance, teleports). Ride log files: **⚙ 메뉴 → 주행 기록 폴더 열기** (open ride log folder; last 30 kept)
- **The windows cover the game** → **⚙ 메뉴 → 창 위치** (window side), or drag them.
- **Something went wrong** → **⚙ 메뉴 → 진단 파일 만들기** (make diagnostics file) and attach the zip from your Desktop to an [Issue](../../issues).
- **Uninstall** → delete the program folder and `%LOCALAPPDATA%\PromiliaSweepRadar`.

## Safety (what it does / doesn't do)

- Does: captures **only the minimap area** (top-left of the screen) and compares it with the map · shows its own windows · saves a ride log of minimap positions on your PC only · downloads public map tiles on first run · checks for a new version
- Doesn't: read or write game memory or files, inject code, touch network packets, **press keys or move the mouse for you**, or need admin rights

## macOS

**Not supported.** The game's PC client is for Windows; on a Mac you would play through an emulator or the mobile version, where the minimap has a different position and size, so the radar cannot find you. Only a Windows build is provided.

## Good to know

- An **unofficial fan tool**, not affiliated with NEXON or Manjuu Games. Use at your own risk; distribution stops if the publisher asks.
- An inquiry about whether this tool is allowed has been sent to NEXON support; the answer will be posted here.
- Habitats are marked as checked **assuming you are mounted**. The scan range (about 100 m every 15 s) is a community-reported value.
- Distances are straight lines on the map (terrain and height are ignored).
- Regions: 새싹 골짜기 (新芽山谷) and 플리스 성방 (弗利斯城邦). Tested on the Korean PC client.

## Credits

- Habitat and teleport coordinates: [promilia.wiki](https://promilia.wiki/map) map data
- Map images: BWiki map tiles (© Manjuu; downloaded at run time, not bundled)
- Minimap icon images © Manjuu

Code: MIT license. Rights to game data and images belong to their owners.
