// Game Help add-on: YouTube help videos for the running game (spec 04).
// Uses undocumented Steam/Decky internals defensively: every access is guarded.
import {
  ButtonItem,
  DropdownItem,
  Field,
  Navigation,
  PanelSection,
  PanelSectionRow,
  Router,
  TextField,
  ToggleField,
} from "@decky/ui";
import { callable, toaster } from "@decky/api";
import { useEffect, useState } from "react";
import { FaBookmark, FaGamepad, FaHistory, FaRegBookmark, FaSearch, FaSync, FaTrash } from "react-icons/fa";
import { resolveSearchGame, type RunningGame } from "./searchGame";

type Item = {
  id: string;
  title: string;
  channel: string;
  duration?: number | null;
  views?: number | null;
  pinned?: boolean;
  game?: string;
  saved?: boolean;
};
type RecentGame = { name: string; appid: string; last_seen: number };
type Result = {
  query?: string;
  provider: string | null;
  items: Item[];
  cached?: boolean;
  offline?: boolean;
  note?: string;
  error?: string;
  quota_used?: number;
  quota_limit?: number;
  ytdlp?: boolean;
};
type GhSettings = {
  enabled: boolean;
  has_key: boolean;
  pin_channel: string;
  quota_used: number;
  quota_limit: number;
  cache_entries?: number;
  ytdlp: boolean;
  topics: string[];
};
type Ach = { id: string; name: string; pct?: number };

const ghGetSettings = callable<[], GhSettings>("gh_get_settings");
const ghSetSettings = callable<[boolean, string], boolean>("gh_set_settings");
const ghSetApiKey = callable<[string], boolean>("gh_set_api_key");
export const ghSearch = callable<[string, string, string, boolean], Result>("gh_search");
const ghInstallYtdlp = callable<[], { ok: boolean; error?: string }>("gh_install_ytdlp");
const ghClearCache = callable<[], { ok: boolean; error?: string }>("gh_clear_cache");
const ghRecentGames = callable<[], RecentGame[]>("gh_recent_games");
const ghSavedVideos = callable<[string?], Item[]>("gh_saved_videos");
const ghToggleSavedVideo = callable<[Item, string?], { ok: boolean; saved?: boolean; items?: Item[]; error?: string }>("gh_toggle_saved_video");

const TOPIC_LABELS: Record<string, string> = {
  walkthrough: "Walkthrough",
  boss: "Boss guide",
  achievements: "Achievements",
  settings: "Best settings (handheld)",
  next: "What to do next",
};

export type { RunningGame };

/** Current foreground game, or null. Router.MainRunningApp is typed in @decky/ui but undocumented. */
export function getRunningGame(): RunningGame | null {
  try {
    const app: any = (Router as any)?.MainRunningApp;
    if (app && app.appid && app.display_name) return { appid: String(app.appid), name: String(app.display_name) };
  } catch {
    /* fall through */
  }
  try {
    const apps: any[] = (Router as any)?.RunningApps ?? [];
    const a = apps.find((x) => x?.display_name);
    if (a) return { appid: String(a.appid), name: String(a.display_name) };
  } catch {
    /* ignore */
  }
  return null;
}

/** Locked achievements via SteamClient.Apps.GetMyAchievementsForApp (undocumented). Non-Steam: []. */
async function getLockedAchievements(appid: string): Promise<Ach[]> {
  try {
    const sc: any = (window as any).SteamClient;
    const fn = sc?.Apps?.GetMyAchievementsForApp;
    if (!fn) return [];
    const res: any = await fn.call(sc.Apps, String(appid));
    const list: any[] = res?.data?.rgAchievements ?? [];
    return list
      .filter((a) => a && !a.bAchieved && a.strName)
      .map((a) => ({
        id: String(a.strID),
        name: String(a.strName),
        pct: typeof a.flAchieved === "number" ? a.flAchieved : undefined,
      }))
      .sort((a, b) => (b.pct ?? 0) - (a.pct ?? 0));
  } catch {
    return [];
  }
}

function openVideo(id: string) {
  const url = `https://www.youtube.com/watch?v=${id}`;
  try {
    Navigation.CloseSideMenus?.();
  } catch {
    /* ignore */
  }
  try {
    Navigation.NavigateToExternalWeb(url);
    return;
  } catch {
    /* fall through */
  }
  try {
    (Router as any).NavigateToExternalWeb(url);
    return;
  } catch {
    /* fall through */
  }
  try {
    (window as any).SteamClient?.URL?.ExecuteSteamURL?.(`steam://openurl/${url}`);
  } catch {
    /* ignore */
  }
}

const fmtDur = (s?: number | null) => {
  if (!s) return "";
  const h = Math.floor(s / 3600),
    m = Math.floor((s % 3600) / 60),
    x = s % 60;
  return h ? `${h}:${String(m).padStart(2, "0")}:${String(x).padStart(2, "0")}` : `${m}:${String(x).padStart(2, "0")}`;
};
const fmtViews = (v?: number | null) =>
  v == null ? "" : v >= 1e6 ? `${(v / 1e6).toFixed(1)}M views` : v >= 1e3 ? `${Math.round(v / 1e3)}K views` : `${v} views`;

export function GameHelpSection() {
  const [game, setGame] = useState<RunningGame | null>(getRunningGame());
  const [cfg, setCfg] = useState<GhSettings | null>(null);
  const [topic, setTopic] = useState("walkthrough");
  const [custom, setCustom] = useState("");
  const [achs, setAchs] = useState<Ach[]>([]);
  const [ach, setAch] = useState<string>("");
  const [res, setRes] = useState<Result | null>(null);
  const [recent, setRecent] = useState<RecentGame[]>([]);
  const [saved, setSaved] = useState<Item[]>([]);
  const [showSaved, setShowSaved] = useState(false);
  const [busy, setBusy] = useState(false);
  const [installBusy, setInstallBusy] = useState(false);
  const [showSettings, setShowSettings] = useState(false);
  const [keyInput, setKeyInput] = useState("");
  const [pinInput, setPinInput] = useState("");

  const loadCfg = async () => {
    try {
      const c = await ghGetSettings();
      setCfg(c);
      setPinInput(c.pin_channel);
    } catch {
      setCfg({ enabled: false, has_key: false, pin_channel: "", quota_used: 0, quota_limit: 0, cache_entries: 0, ytdlp: false, topics: [] });
    }
  };

  const loadLibrary = async () => {
    try {
      const [rec, sav] = await Promise.all([ghRecentGames(), ghSavedVideos("")]);
      setRecent(rec ?? []);
      setSaved(sav ?? []);
    } catch {
      /* ignore */
    }
  };

  const run = async (t: string, extra = "", refresh = false, detected: RunningGame | null = null) => {
    const target = resolveSearchGame(detected, game);
    if (!target) return;
    setBusy(true);
    try {
      setRes(await ghSearch(target.name, t, extra, refresh));
    } finally {
      setBusy(false);
      loadCfg();
      loadLibrary();
    }
  };

  const detectAndLoad = () => {
    const detected = getRunningGame();
    setGame(detected);
    setAch("");
    if (detected) {
      run(topic, "", false, detected);
      getLockedAchievements(detected.appid).then(setAchs);
    } else {
      setAchs([]);
      setRes(null);
    }
  };

  const pickRecentGame = (rg: RecentGame) => {
    const chosen: RunningGame = { appid: rg.appid || "", name: rg.name };
    setGame(chosen);
    setAch("");
    setShowSaved(false);
    run(topic, "", false, chosen);
    if (rg.appid) getLockedAchievements(rg.appid).then(setAchs);
    else setAchs([]);
  };

  const toggleSave = async (v: Item) => {
    const r = await ghToggleSavedVideo(v, game?.name ?? v.game ?? "");
    if (r.ok) {
      setSaved(r.items ?? []);
      toaster.toast({ title: "Game Help", body: r.saved ? "Guide bookmarked" : "Removed bookmark" });
    }
  };

  useEffect(() => {
    loadCfg();
    loadLibrary();
    const detected = getRunningGame();
    setGame(detected);
    if (detected) {
      run("walkthrough", "", false, detected);
      getLockedAchievements(detected.appid).then(setAchs);
    }
  }, []);

  if (cfg && !cfg.enabled) {
    return (
      <PanelSection title="Game Help">
        <PanelSectionRow>
          <ToggleField
            label="Enable Game Help"
            checked={false}
            onChange={async (v) => {
              await ghSetSettings(v, cfg.pin_channel);
              loadCfg();
            }}
          />
        </PanelSectionRow>
      </PanelSection>
    );
  }

  const savedIds = new Set(saved.map((x) => x.id));
  const mode = res?.provider === "api" ? "YouTube API" : res?.provider === "yt-dlp" ? "No-key (yt-dlp)" : res?.provider ?? "";
  const quotaPct = cfg && cfg.quota_limit > 0 ? Math.min(100, Math.round((cfg.quota_used / cfg.quota_limit) * 100)) : 0;

  const renderVideoCard = (v: Item) => {
    const dur = fmtDur(v.duration);
    const isBookmarked = savedIds.has(v.id);
    return (
      <div key={v.id}>
        <PanelSectionRow>
          <ButtonItem layout="below" onClick={() => openVideo(v.id)}>
            <div style={{ display: "flex", gap: 9, alignItems: "center", textAlign: "left", width: "100%" }}>
              <div style={{ position: "relative", width: 96, height: 54, flexShrink: 0, borderRadius: 6, overflow: "hidden", background: "#0b111b" }}>
                <img
                  src={`https://i.ytimg.com/vi/${v.id}/mqdefault.jpg`}
                  alt={v.title}
                  style={{ width: "100%", height: "100%", objectFit: "cover", display: "block" }}
                />
                {dur && (
                  <span
                    style={{
                      position: "absolute",
                      right: 3,
                      bottom: 3,
                      background: "rgba(0, 0, 0, 0.82)",
                      color: "#fff",
                      fontSize: 9,
                      fontFamily: "monospace",
                      fontWeight: 700,
                      padding: "1px 4px",
                      borderRadius: 3,
                    }}
                  >
                    {dur}
                  </span>
                )}
              </div>
              <div style={{ fontSize: 11, lineHeight: 1.3, overflow: "hidden", flex: 1 }}>
                {v.pinned && (
                  <span
                    style={{
                      display: "inline-block",
                      background: "rgba(20, 212, 180, 0.18)",
                      color: "#43ecd0",
                      fontSize: 9,
                      fontWeight: 700,
                      padding: "1px 5px",
                      borderRadius: 4,
                      marginBottom: 2,
                      marginRight: 4,
                    }}
                  >
                    PINNED
                  </span>
                )}
                {isBookmarked && (
                  <span
                    style={{
                      display: "inline-block",
                      background: "rgba(255, 176, 32, 0.18)",
                      color: "#ffc252",
                      fontSize: 9,
                      fontWeight: 700,
                      padding: "1px 5px",
                      borderRadius: 4,
                      marginBottom: 2,
                    }}
                  >
                    SAVED
                  </span>
                )}
                <div
                  style={{
                    fontWeight: 700,
                    display: "-webkit-box",
                    WebkitLineClamp: 2,
                    WebkitBoxOrient: "vertical",
                    overflow: "hidden",
                  }}
                >
                  {v.title}
                </div>
                <div style={{ opacity: 0.72, fontSize: 10, marginTop: 2 }}>
                  {[v.channel, v.game && showSaved ? v.game : "", fmtViews(v.views)].filter(Boolean).join(" · ")}
                </div>
              </div>
            </div>
          </ButtonItem>
        </PanelSectionRow>
        <PanelSectionRow>
          <ButtonItem layout="below" onClick={() => toggleSave(v)}>
            <span style={{ display: "inline-flex", alignItems: "center", gap: 6, fontSize: 11 }}>
              {isBookmarked ? <FaBookmark style={{ color: "#ffc252" }} /> : <FaRegBookmark />}
              {isBookmarked ? "Remove Bookmark" : "Bookmark Guide"}
            </span>
          </ButtonItem>
        </PanelSectionRow>
      </div>
    );
  };

  return (
    <PanelSection title="Game Help">
      {saved.length > 0 && (
        <PanelSectionRow>
          <ToggleField label={`Saved Guides (${saved.length})`} checked={showSaved} onChange={setShowSaved} />
        </PanelSectionRow>
      )}

      {showSaved ? (
        saved.length === 0 ? (
          <PanelSectionRow>
            <div style={{ fontSize: 11.5, color: "#9eb3cc" }}>No bookmarked guides yet.</div>
          </PanelSectionRow>
        ) : (
          saved.map(renderVideoCard)
        )
      ) : !game ? (
        <>
          <PanelSectionRow>
            <div
              style={{
                background: "rgba(255, 255, 255, 0.04)",
                border: "1px solid rgba(255, 255, 255, 0.09)",
                borderRadius: 8,
                padding: "10px",
                fontSize: 11.5,
                color: "#9eb3cc",
                display: "flex",
                alignItems: "center",
                gap: 8,
              }}
            >
              <FaGamepad style={{ flexShrink: 0, color: "#14d4b4" }} />
              <span>Launch a game or pick from Recent Games below to browse cached walkthroughs and guides.</span>
            </div>
          </PanelSectionRow>
          <PanelSectionRow>
            <ButtonItem layout="below" onClick={detectAndLoad}>
              <span style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
                <FaSync /> Detect Running Game
              </span>
            </ButtonItem>
          </PanelSectionRow>
          {recent.length > 0 && (
            <PanelSectionRow>
              <DropdownItem
                label="Recent games"
                rgOptions={[
                  { data: "", label: "Browse a recent game…" },
                  ...recent.map((rg) => ({ data: rg.name, label: rg.name })),
                ]}
                selectedOption=""
                onChange={(o) => {
                  const hit = recent.find((x) => x.name === o.data);
                  if (hit) pickRecentGame(hit);
                }}
              />
            </PanelSectionRow>
          )}
        </>
      ) : (
        <>
          <PanelSectionRow>
            <Field
              label={game.name}
              description={[
                mode,
                res?.cached ? "cached" : "",
                res?.offline ? "OFFLINE" : "",
                cfg?.has_key ? `${cfg.quota_used}/${cfg.quota_limit} API today` : "",
              ]
                .filter(Boolean)
                .join(" · ")}
            />
          </PanelSectionRow>
          {recent.length > 1 && (
            <PanelSectionRow>
              <DropdownItem
                label="Switch game"
                rgOptions={recent.map((rg) => ({ data: rg.name, label: rg.name }))}
                selectedOption={game.name}
                onChange={(o) => {
                  const hit = recent.find((x) => x.name === o.data);
                  if (hit) pickRecentGame(hit);
                }}
              />
            </PanelSectionRow>
          )}
          <PanelSectionRow>
            <DropdownItem
              label="Topic"
              rgOptions={Object.keys(TOPIC_LABELS).map((k) => ({ data: k, label: TOPIC_LABELS[k] }))}
              selectedOption={topic}
              onChange={(o) => {
                setTopic(o.data);
                setAch("");
                run(o.data);
              }}
            />
          </PanelSectionRow>
          {achs.length > 0 && (
            <PanelSectionRow>
              <DropdownItem
                label={`Locked achievements (${achs.length})`}
                rgOptions={[
                  { data: "", label: "Pick an achievement…" },
                  ...achs.slice(0, 100).map((a) => ({
                    data: a.name,
                    label: a.pct != null ? `${a.name} (${a.pct.toFixed(1)}%)` : a.name,
                  })),
                ]}
                selectedOption={ach}
                onChange={(o) => {
                  setAch(o.data);
                  if (o.data) run("achievement", o.data);
                }}
              />
            </PanelSectionRow>
          )}
          <PanelSectionRow>
            <TextField label="Custom search" value={custom} onChange={(e) => setCustom(e.target.value)} />
          </PanelSectionRow>
          <PanelSectionRow>
            <ButtonItem layout="below" disabled={busy || !custom.trim()} onClick={() => run("custom", custom.trim())}>
              <span style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
                <FaSearch /> Search “{game.name} {custom.trim()}”
              </span>
            </ButtonItem>
          </PanelSectionRow>

          {busy && (
            <PanelSectionRow>
              <div style={{ fontSize: 11.5, color: "#43ecd0" }}>Searching YouTube guides…</div>
            </PanelSectionRow>
          )}
          {res?.error && (
            <PanelSectionRow>
              <div
                style={{
                  background: "rgba(255, 59, 92, 0.14)",
                  border: "1px solid rgba(255, 59, 92, 0.4)",
                  borderRadius: 7,
                  padding: "6px 8px",
                  color: "#ff8c9e",
                  fontSize: 11,
                }}
              >
                {res.error}
              </div>
            </PanelSectionRow>
          )}
          {res?.note && !res.error && (
            <PanelSectionRow>
              <div
                style={{
                  background: "rgba(255, 176, 32, 0.12)",
                  border: "1px solid rgba(255, 176, 32, 0.35)",
                  borderRadius: 7,
                  padding: "6px 8px",
                  color: "#ffc252",
                  fontSize: 11,
                }}
              >
                {res.note}
              </div>
            </PanelSectionRow>
          )}

          {(res?.items ?? []).map(renderVideoCard)}

          {res && res.items.length > 0 && (
            <PanelSectionRow>
              <div style={{ fontSize: 10, opacity: 0.6 }}>Opens in the Steam overlay browser (press B to return).</div>
            </PanelSectionRow>
          )}
          <PanelSectionRow>
            <ButtonItem layout="below" disabled={busy} onClick={() => run(ach ? "achievement" : topic, ach, true)}>
              <span style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
                <FaSync /> Refresh Results
              </span>
            </ButtonItem>
          </PanelSectionRow>
          <PanelSectionRow>
            <ButtonItem layout="below" onClick={detectAndLoad}>
              <span style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
                <FaHistory /> Detect Current Game
              </span>
            </ButtonItem>
          </PanelSectionRow>
        </>
      )}

      <PanelSectionRow>
        <ToggleField label="Game Help settings" checked={showSettings} onChange={setShowSettings} />
      </PanelSectionRow>
      {showSettings && cfg && (
        <>
          <PanelSectionRow>
            <ToggleField
              label="Enable Game Help"
              checked={cfg.enabled}
              onChange={async (v) => {
                await ghSetSettings(v, cfg.pin_channel);
                loadCfg();
              }}
            />
          </PanelSectionRow>
          <PanelSectionRow>
            <TextField
              label={cfg.has_key ? "YouTube API key (saved)" : "YouTube API key (optional)"}
              bIsPassword
              value={keyInput}
              onChange={(e) => setKeyInput(e.target.value)}
            />
          </PanelSectionRow>
          <PanelSectionRow>
            <ButtonItem
              layout="below"
              onClick={async () => {
                await ghSetApiKey(keyInput);
                setKeyInput("");
                loadCfg();
              }}
            >
              {keyInput ? "Save API key" : "Clear API key"}
            </ButtonItem>
          </PanelSectionRow>
          {cfg.has_key && cfg.quota_limit > 0 && (
            <PanelSectionRow>
              <div style={{ fontSize: 10.5, color: "#9eb3cc" }}>
                <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 4 }}>
                  <span>Daily API quota guard</span>
                  <span style={{ fontFamily: "monospace" }}>
                    {cfg.quota_used}/{cfg.quota_limit}
                  </span>
                </div>
                <div style={{ height: 5, borderRadius: 99, background: "rgba(255, 255, 255, 0.1)", overflow: "hidden" }}>
                  <div
                    style={{
                      width: `${quotaPct}%`,
                      height: "100%",
                      background: quotaPct > 85 ? "#ffb020" : "#14d4b4",
                    }}
                  />
                </div>
              </div>
            </PanelSectionRow>
          )}
          <PanelSectionRow>
            <TextField
              label="Pinned channel ID (UC…), e.g. VetTV"
              value={pinInput}
              onChange={(e) => setPinInput(e.target.value)}
              onBlur={() => ghSetSettings(cfg.enabled, pinInput).then(loadCfg)}
            />
          </PanelSectionRow>
          <PanelSectionRow>
            <Field label="No-key fallback" description={cfg.ytdlp ? "yt-dlp ready" : "yt-dlp not installed"} />
          </PanelSectionRow>
          {!cfg.ytdlp && (
            <PanelSectionRow>
              <ButtonItem
                layout="below"
                disabled={installBusy}
                onClick={async () => {
                  setInstallBusy(true);
                  try {
                    const r = await ghInstallYtdlp();
                    if (!r.ok) setRes({ provider: null, items: [], error: r.error });
                    else toaster.toast({ title: "Deck Live", body: "Verified yt-dlp 2026.12.12 installed" });
                    await loadCfg();
                  } finally {
                    setInstallBusy(false);
                  }
                }}
              >
                {installBusy ? "Downloading & verifying…" : "Download yt-dlp 2026.12.12 (SHA256)"}
              </ButtonItem>
            </PanelSectionRow>
          )}
          <PanelSectionRow>
            <ButtonItem
              layout="below"
              onClick={async () => {
                const r = await ghClearCache();
                if (r.ok) toaster.toast({ title: "Deck Live", body: "Cleared Game Help cache" });
                await loadCfg();
              }}
            >
              <span style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
                <FaTrash /> Clear Cache ({cfg.cache_entries ?? 0} saved)
              </span>
            </ButtonItem>
          </PanelSectionRow>
        </>
      )}
    </PanelSection>
  );
}

/** Pre-fetch the default topic when a game starts (one cached search, after the game settles). */
export function registerGameHelpPrefetch(): () => void {
  try {
    const sc: any = (window as any).SteamClient;
    const reg = sc?.GameSessions?.RegisterForAppLifetimeNotifications;
    if (!reg) return () => {};
    const h = reg.call(sc.GameSessions, (n: any) => {
      if (!n?.bRunning) return;
      setTimeout(() => {
        const g = getRunningGame();
        if (g && String(g.appid) === String(n.unAppID)) {
          ghGetSettings()
            .then((c) => {
              if (c.enabled) ghSearch(g.name, "walkthrough", "", false);
            })
            .catch(() => {});
        }
      }, 20000);
    });
    return () => {
      try {
        h?.unregister?.();
      } catch {
        /* ignore */
      }
    };
  } catch {
    return () => {};
  }
}
