# LimitPane · AI quota monitor for macOS

**Will your AI quota last until the next reset?** A floating macOS companion for [CodexBar](https://github.com/steipete/CodexBar) that shows how a burst of parallel work changes the answer.

**Requires the separately installed [CodexBar CLI](https://github.com/steipete/CodexBar/blob/main/docs/cli.md).** T3 Code is optional. LimitPane ships in English. [Translations are welcome.](#contribute-a-translation)

## Why use both?

CodexBar handles provider sign-ins and quota collection. It already shows balances, [pace and estimated run-out times](https://github.com/steipete/CodexBar/blob/main/docs/ui.md#pace-tracking). LimitPane reads the CLI's JSON output and keeps recent observations so you can compare different workloads in one window.

Suppose you started several agents ten minutes ago. The same remaining quota can tell three stories.

| Recent usage | Example forecast | What it tells you |
| --- | --- | --- |
| 10 minutes | **0% ≈14:30** | If this burst continues, you could run out this afternoon. |
| 1 hour | **≈8%** | At the last hour's average, you could just make it to reset. |
| 24 hours | **≈41%** | Your longer-term pace leaves room for more work. |

These numbers are illustrative. Estimates use the current quota cycle and change with your activity.

- **See an early reset before the weekly timer reaches zero.** A scheduled announcement can move the countdown and forecast together. Hover to compare the regular deadline. Unconfirmed hints stay separate.
- **See whether predictions held up.** Check local hypotheses against observed quota drops. The panel counts hits, misses and cases with insufficient data.
- **Find what changed during a busy session.** Compare free space, swap and selected cache sizes over an hour or a day. LimitPane does not delete files.
- **Return to an agent that needs input.** With [T3 Code](https://github.com/pingdotgg/t3code), expand **Projects** to see running or pinned chats and open them in T3.

Supported readings include Codex, Claude, Gemini through Antigravity and GitHub Copilot when available. Choose weekly, five-hour or combined views. Five-hour windows omit the daily estimate. The combined view recommends a subscription to use first.

## Install from source

Use a Mac with Xcode Command Line Tools, Python 3.13 and the [CodexBar CLI](https://github.com/steipete/CodexBar). The collector uses the Python standard library. Build with a recent macOS SDK and Swift compiler. There is no prebuilt or notarized download.

Set up your providers in CodexBar first. Check that `codexbar` is available in `~/.local/bin`, `/opt/homebrew/bin` or `/usr/local/bin`. The installer checks for the CLI before it changes the app or any background jobs. Neither T3 Code nor an API key for LimitPane is required.

```sh
git clone https://github.com/Kifrip/LimitPane.git
cd LimitPane
swiftc --version
python3.13 --version
command -v codexbar
python3.13 -B -m unittest discover -s scripts/agent_usage
python3.13 -B scripts/agent_usage/install_widget.py
```

Keep this checkout in a trusted, stable folder. The installer builds and signs `~/Applications/LimitPane.app` locally and registers three per-user LaunchAgents. Existing installations under `~/Applications/Limits.app` retain their original location. The panel starts at login. The quota collector runs every three minutes and the disk sampler every minute. They execute Python from this checkout even when the panel is closed. Review changes before pulling updates and rerun the installer after updating. No administrator access is required.

### Choose the connections

The installer accepts two optional flags. Include your chosen flags again when reinstalling.

- `--no-reset-news` disables the unofficial tracker and X profile requests. Provider checks, local usage forecasts and disk tracking continue.
- `--github-fallback` allows an extra check through an already signed-in GitHub CLI when CodexBar cannot report Copilot. This uses the undocumented GitHub endpoint `/copilot_internal/user`, which can change. New installations leave this fallback off.

For example, to check quotas without the public news feeds or the extra GitHub call, run `python3.13 -B scripts/agent_usage/install_widget.py --no-reset-news`.

## Read the panel

Providers and news feeds start in parallel. Each quota appears as soon as its provider responds, while slower providers keep their previous readings. The panel watches for changes and also checks periodically. Only completed polls update the history, notifications and local routing feed.

For Claude, LimitPane tries OAuth first. To allow it, open **CodexBar → Settings → Providers → Claude → Allow reading Claude Code’s credentials** and refresh in CodexBar. This is optional. With the CLI fallback, the panel shows a complete quota response while CodexBar closes the terminal. If the command fails, the panel restores the previous confirmed reading. The refresh indicator stops when the quota requests finish, even if news feeds are still loading.

Click the **clock** next to Refresh in the expanded panel to switch between two views. The choice persists across tabs and launches.

- **Compare rates** (default) shows recent usage over several periods.
- **Single forecast** shows when you could run out or how much should remain at the next reset. It uses the longest displayed period with enough data, up to 24 hours for weekly and monthly quotas or one hour for a five-hour window. The ten-minute estimate can appear first while history builds.

**All** shows both windows. The bar is the balance left now. For example, **1h 0% ≈14:30** means that at the last hour's pace, the quota could run out around 14:30. **≈42%** means the estimated balance at reset. An asterisk marks partial history. Superscript **⁺¹** means the next calendar day. Hover for details. Estimates appear as measurements accumulate. The short estimate needs ten minutes of recent samples and longer estimates need at least thirty minutes.

**Announced** indicates an announced early reset. Its time may be a tracker estimate. Hover over the countdown to see the ordinary reset too. Hints and the blue **Reset predictions** section do not change the reset date. LimitPane never redeems a reset or sends an AI prompt.

## Contribute a translation

We’d love to see LimitPane in your language. A pull request with just a few translated strings is welcome. Missing strings fall back to English.

Right-click the panel and choose **Language**. **System Default** follows your macOS language preferences. Select **English** to override them. Switching languages immediately reuses the latest readings. It keeps the original timestamps and leaves the regular collection schedule unchanged. Use **Refresh** to request new readings. The panel and collector share the same catalog, so your translation also covers notifications. Project names, notes and quoted posts keep their original wording.

1. Copy [`en.lproj/Localizable.strings`](scripts/agent_usage/widget/Resources/en.lproj/Localizable.strings) to a sibling folder named for the language, such as `fr.lproj/Localizable.strings` or `pt-BR.lproj/Localizable.strings`.
2. Set `language_name` to the language’s own name. Translate the values on the right and leave keys unchanged. For a partial translation, omit the lines you haven’t translated yet.
3. Keep one entry per line in UTF-8. Preserve placeholders such as `%1$@` and `%2$@` exactly once each. You can reorder them. Use `%%` for a percent sign and `\n` for a line break. The `date_format` value uses Apple's DateFormatter patterns.
4. Run `python3.13 -B -m unittest discover -s scripts/agent_usage` from the repository root. Rebuild using your usual install options, select your language and check the compact and expanded views. New catalogs appear in the menu automatically.
5. Open a pull request with just the new catalog. Please leave personal usage data, chat titles and screenshots of real accounts out of the pull request.

## Data and network

- The panel reads local files under `~/.local/share/agent-usage/`. They include quota samples, reset news, predictions, disk totals, and optional project pins and notes. Treat these files as private. Never attach them to a public issue.
- The collector runs `codexbar usage --provider … --json` with your existing provider sign-ins. LimitPane does not bundle CodexBar or require its menu bar window to remain open. Only opt in to the extra GitHub check if you want to monitor the current `gh` account. The installed job passes the two settings explicitly. For compatibility with older jobs, running `widget.py` directly enables both unless you set `LIMITS_GITHUB_FALLBACK=0` or `LIMITS_RESET_NEWS=0`. Providers may require permission or change their usage formats.
- The collector fetches public news from [Codex Resets](https://codex-resets.com/), [Claude Resets](https://claude-resets.com/) and public X profiles via [FxTwitter](https://github.com/FxEmbed/FxEmbed). Data from [Gemini Resets](https://gemini-resets.com/) is used under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). LimitPane summarizes and reformats reset information for the panel and local notifications. These are third-party services. They receive normal network requests, without your quota history or chat data.
- Disk sampling reads volume and swap counters and periodically measures selected developer folders. The optional T3 integration reads local SQLite metadata in read-only mode. The panel can display chat titles, project names and personal notes. Check screenshots before sharing them.
- No hosted service is required. The `usage.json` feed for local tools stays on your Mac. The optional [t3-autopilot](https://github.com/pablosalme/t3-autopilot) integration checks the age of a local Zen policy if installed.
- Forecasts build their own history in `widget.json`. A numeric backup in `pace-history.json` restores recent samples across restarts if the report is unavailable. The temporary `widget-live.json` holds updates in progress. A missing window can return without losing its observations. Gemini forecasts tolerate small usage corrections of up to two percentage points within one window. Raw percentages stay unchanged. A reset to zero, a larger drop or a long gap starts a new trend. An existing `quotas.jsonl` can seed older observations for the offline `check_forecast.py` diagnostic. An optional `confirmed-resets.json` can supply manually verified events. The menu shows a detailed report only if a separate tool has written `index.html`. None of these files is required.
- The tests use artificial inputs by default. Keep the optional local preview flags private. They can read real T3 or quota data and save screenshots.

## License and credits

The original LimitPane code is available under the [MIT license](LICENSE). Third-party software, data feeds and posts remain subject to their own terms.

[CodexBar](https://github.com/steipete/CodexBar) by Peter Steinberger is a separate project under the [MIT license](https://github.com/steipete/CodexBar/blob/main/LICENSE). See its [CLI documentation](https://github.com/steipete/CodexBar/blob/main/docs/cli.md) for provider setup and available commands. This community project is independent of the CodexBar maintainers and the supported AI providers.

## Stop and uninstall

Quit the panel. Unload the three jobs and move their property lists out of the login folder. These commands keep a backup and leave your data intact.

```sh
backup="$(mktemp -d "$HOME/limits-disabled.XXXXXX")" || exit 1
for job in panel widget disk; do
  label="local.agent-usage.$job"
  launchctl bootout "gui/$(id -u)/$label"
  mv "$HOME/Library/LaunchAgents/$label.plist" "$backup/"
done
```

You can then move `~/Applications/LimitPane.app` and the checkout to the Trash. The data directory may also be used by other local tools. Review its contents before removing anything.
