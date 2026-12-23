import {
  ButtonItem,
  DialogButton,
  DropdownItem,
  Field,
  Focusable,
  PanelSection,
  PanelSectionRow,
  SliderField,
  TextField,
  ToggleField,
  staticClasses,
} from "@decky/ui";
import { addEventListener, removeEventListener, callable, definePlugin, toaster } from "@decky/api";
import { useEffect, useRef, useState } from "react";
import {
  FaBroadcastTower,
  FaCheckCircle,
  FaCircle,
  FaExclamationTriangle,
  FaHeadphones,
  FaKey,
  FaMicrophone,
  FaMicrophoneSlash,
  FaPause,
  FaPlay,
  FaSlidersH,
  FaStethoscope,
  FaStop,
  FaSync,
  FaTrash,
} from "react-icons/fa";
import { GameHelpSection, registerGameHelpPrefetch } from "./gamehelp";

type Platform = { id: string; label: string; needs_url: boolean; url_hint?: string };
type AudioSource = { id: string; label: string };
type AudioDevices = { mics: AudioSource[]; default_sink: string | null; default_mic: string | null };
type State = {
  version?: string;
  platforms: Platform[];
  presets: string[];
  bitrates: Record<string, Record<string, number>>;
  platform: string;
  preset: string;
  mic: boolean;
  mic_device?: string;
  mic_gain: number;
  game_vol: number;
  av_offset: number;
  pause_text?: string;
  alerts_enabled?: boolean;
  has_key: Record<string, boolean>;
  custom_urls: Record<string, string>;
  live: boolean;
  recording?: boolean;
  recording_file?: string | null;
  started_at: number | null;
  error: string;
  reconnecting?: number;
  mic_muted?: boolean;
  paused?: boolean;
  mode?: string | null;
  live_controls?: boolean;
  mic_mute_capable?: boolean;
  pause_capable?: boolean;
  slate_capable?: boolean;
};
type Health = {
  mode?: string;
  fps?: number;
  kbps?: number;
  dropped?: number;
  duplicated?: number;
  q_overruns?: number;
  lag_ms?: number | null;
  gap_ms?: number;
};
type Status = {
  live: boolean;
  recording?: boolean;
  recording_file?: string | null;
  started_at: number | null;
  error: string;
  reconnecting?: number;
  mic_muted?: boolean;
  paused?: boolean;
  mode?: string | null;
  live_controls?: boolean;
  mic_mute_capable?: boolean;
  pause_capable?: boolean;
  slate_capable?: boolean;
};
type StreamAlert = { level: string; title: string; body: string };
type IngestCheck = { ok: boolean; host: string | null; port: number | null; tls: boolean; rtt_ms: number | null; error?: string };
type PresetRec = { preset: string; change: boolean; reason: string };
type Diag = {
  ok: boolean;
  elements: Record<string, boolean>;
  nodes: string[];
  node: string | null;
  encoder: string | null;
  file: string | null;
  size: number;
  error: string;
  game_source: string | null;
  mic_source: string | null;
  game_peak_db: number | null;
  av_offset?: number;
  mode?: string | null;
  seconds?: number;
  frames?: number | null;
  expected_frames?: number | null;
  file_duration?: number | null;
  max_gap_ms?: number | null;
  dropped?: number | null;
  duplicated?: number | null;
  src_fps?: number | null;
  media_duration?: number | null;
  wall_seconds?: number | null;
  warnings?: string[];
  ingest_check?: IngestCheck | null;
  recommendation?: PresetRec | null;
};
type TabId = "stream" | "help" | "setup" | "diag";

const getState = callable<[], State>("get_state");
const saveSettings = callable<[string, string, boolean, number, number, number, string?, string?, boolean?], boolean>("save_settings");
const setPauseText = callable<[string], { ok: boolean; pause_text: string }>("set_pause_text");
const setAlertsEnabled = callable<[boolean], { ok: boolean; alerts_enabled: boolean }>("set_alerts_enabled");
const listAudioDevices = callable<[], AudioDevices>("list_audio_devices");
const setStreamKey = callable<[string, string], boolean>("set_stream_key");
const clearStreamKey = callable<[string], boolean>("clear_stream_key");
const setCustomUrl = callable<[string, string], { ok: boolean; error?: string }>("set_custom_url");
const startStream = callable<[], { ok: boolean; error?: string }>("start_stream");
const startRecording = callable<[], { ok: boolean; file?: string; error?: string }>("start_recording");
const reloadAudio = callable<[], { ok: boolean; error?: string }>("reload_audio");
const stopStream = callable<[], boolean>("stop_stream");
const setMicMute = callable<[boolean], { ok: boolean; mic_muted?: boolean; error?: string }>("set_mic_mute");
const setStreamPaused = callable<[boolean], { ok: boolean; paused?: boolean; error?: string }>("set_stream_paused");
const setLiveVolumes = callable<[number | null, number | null], { ok: boolean; game_vol: number; mic_gain: number }>("set_live_volumes");
const runDiagnostics = callable<[], Diag>("run_diagnostics");

const fmt = (rawSeconds: number) => {
  const s = Math.max(0, Math.floor(rawSeconds));
  return [Math.floor(s / 3600), Math.floor((s % 3600) / 60), s % 60]
    .map((n) => String(n).padStart(2, "0"))
    .join(":");
};

const TABS: { id: TabId; label: string }[] = [
  { id: "stream", label: "Audio" },
  { id: "help", label: "Help" },
  { id: "setup", label: "Setup" },
  { id: "diag", label: "Diag" },
];

function Content() {
  const [st, setSt] = useState<State | null>(null);
  const [tab, setTab] = useState<TabId>("stream");
  const [keyInput, setKeyInput] = useState("");
  const [urlInput, setUrlInput] = useState("");
  const [pauseInput, setPauseInput] = useState("STREAM PAUSED — BE RIGHT BACK");
  const [mics, setMics] = useState<AudioSource[]>([]);
  const [busy, setBusy] = useState(false);
  const [ctrlBusy, setCtrlBusy] = useState(false);
  const [diag, setDiag] = useState<Diag | null>(null);
  const [diagBusy, setDiagBusy] = useState(false);
  const [health, setHealth] = useState<Health>({});
  const [now, setNow] = useState(Date.now() / 1000);
  const volTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const loadAudioDevices = async () => {
    try {
      const res = await listAudioDevices();
      setMics(res.mics ?? []);
    } catch {
      /* ignore when pactl unavailable */
    }
  };

  const refresh = async () => {
    const s = await getState();
    setSt(s);
    if (!s.live) setHealth({});
    setUrlInput(s.custom_urls[s.platform] ?? "");
    setPauseInput(s.pause_text ?? "STREAM PAUSED — BE RIGHT BACK");
  };

  useEffect(() => {
    refresh();
    loadAudioDevices();
    const t = setInterval(() => setNow(Date.now() / 1000), 1000);
    const l = addEventListener<[Status]>("stream_status", (s) => {
      setSt((p) => (p ? { ...p, ...s } : p));
      if (!s.live) setHealth({});
    });
    const h = addEventListener<[Health]>("stream_health", (x) => setHealth(x));
    const a = addEventListener<[StreamAlert]>("stream_alert", (ev) => {
      toaster.toast({ title: ev.title || "Deck Live", body: ev.body });
    });
    return () => {
      clearInterval(t);
      if (volTimer.current) clearTimeout(volTimer.current);
      removeEventListener("stream_status", l);
      removeEventListener("stream_health", h);
      removeEventListener("stream_alert", a);
    };
  }, []);

  if (!st) {
    return (
      <PanelSection>
        <PanelSectionRow>
          <div style={{ fontSize: 12, opacity: 0.75, padding: "8px 0" }}>Loading Deck Live…</div>
        </PanelSectionRow>
      </PanelSection>
    );
  }

  const plat = st.platforms.find((p) => p.id === st.platform);
  const effectiveKbps = st.bitrates?.[st.platform]?.[st.preset] ?? "?";
  const droppedTotal = (health.dropped ?? 0) + (health.q_overruns ?? 0);
  const hasStall = (health.gap_ms ?? 0) > 500 || (health.fps !== undefined && (health.kbps ?? 1) === 0);

  const update = async (patch: Partial<State>) => {
    const n = { ...st, ...patch };
    setSt(n);
    await saveSettings(
      n.platform,
      n.preset,
      n.mic,
      n.mic_gain,
      n.game_vol,
      n.av_offset,
      n.mic_device ?? "",
      n.pause_text ?? "STREAM PAUSED — BE RIGHT BACK",
      n.alerts_enabled ?? true,
    );
    if (patch.platform) {
      setKeyInput("");
      setUrlInput(n.custom_urls[n.platform] ?? "");
    }
  };

  const updateVolume = (kind: "game" | "mic", value: number) => {
    const next = kind === "game" ? { ...st, game_vol: value } : { ...st, mic_gain: value };
    setSt(next);
    if (volTimer.current) clearTimeout(volTimer.current);
    volTimer.current = setTimeout(() => {
      if (next.live && next.live_controls) {
        setLiveVolumes(kind === "game" ? value : null, kind === "mic" ? value : null);
      } else {
        saveSettings(
          next.platform,
          next.preset,
          next.mic,
          next.mic_gain,
          next.game_vol,
          next.av_offset,
          next.mic_device ?? "",
          next.pause_text ?? "STREAM PAUSED — BE RIGHT BACK",
        );
      }
    }, 90);
  };

  const toggleLive = async () => {
    setBusy(true);
    try {
      if (st.live) {
        const recFile = st.recording ? st.recording_file : null;
        await stopStream();
        setHealth({});
        if (recFile) {
          toaster.toast({ title: "Deck Live", body: `Saved recording: ${recFile.split("/").pop()}` });
        }
      } else {
        const r = await startStream();
        if (!r.ok) toaster.toast({ title: "Deck Live", body: r.error ?? "Failed to start" });
      }
      await refresh();
    } finally {
      setBusy(false);
    }
  };

  const handleStartRecording = async () => {
    setBusy(true);
    try {
      const r = await startRecording();
      if (!r.ok) toaster.toast({ title: "Deck Live", body: r.error ?? "Failed to record" });
      else if (r.file) toaster.toast({ title: "Deck Live", body: `Recording to ${r.file.split("/").pop()}` });
      await refresh();
    } finally {
      setBusy(false);
    }
  };

  const toggleMicMute = async () => {
    setCtrlBusy(true);
    try {
      const r = await setMicMute(!st.mic_muted);
      if (!r.ok && r.error) toaster.toast({ title: "Deck Live", body: r.error });
    } finally {
      setCtrlBusy(false);
    }
  };

  const togglePause = async () => {
    setCtrlBusy(true);
    try {
      const r = await setStreamPaused(!st.paused);
      if (!r.ok && r.error) toaster.toast({ title: "Deck Live", body: r.error });
    } finally {
      setCtrlBusy(false);
    }
  };

  const handleReloadAudio = async () => {
    setCtrlBusy(true);
    try {
      const r = await reloadAudio();
      if (!r.ok && r.error) toaster.toast({ title: "Deck Live", body: r.error });
      else toaster.toast({ title: "Deck Live", body: "Reloaded audio devices" });
    } finally {
      setCtrlBusy(false);
    }
  };

  const statusTone = st.live
    ? st.reconnecting
      ? { bg: "rgba(255, 176, 32, 0.16)", border: "rgba(255, 176, 32, 0.55)", dot: "#ffb020", label: `RECONNECTING (${st.reconnecting})` }
      : st.paused
      ? { bg: "rgba(255, 176, 32, 0.16)", border: "rgba(255, 176, 32, 0.55)", dot: "#ffb020", label: st.slate_capable ? "PAUSED · BRB SLATE" : "PAUSED · PRIVACY" }
      : st.recording
      ? { bg: "rgba(255, 114, 67, 0.18)", border: "rgba(255, 114, 67, 0.6)", dot: "#ff7243", label: "RECORDING LOCAL" }
      : { bg: "rgba(255, 59, 92, 0.16)", border: "rgba(255, 59, 92, 0.6)", dot: "#ff3b5c", label: "LIVE ON AIR" }
    : { bg: "rgba(255, 255, 255, 0.05)", border: "rgba(255, 255, 255, 0.12)", dot: "#7c8ea6", label: "OFFLINE" };

  const micOptions = [
    { data: "", label: "Auto (System Default)" },
    ...mics.map((m) => ({ data: m.id, label: m.label })),
  ];
  if (st.mic_device && !micOptions.some((o) => o.data === st.mic_device)) {
    micOptions.push({ data: st.mic_device, label: `${st.mic_device} (saved)` });
  }

  return (
    <>
      <PanelSection>
        <PanelSectionRow>
          <div
            style={{
              background: "linear-gradient(155deg, rgba(16, 26, 40, 0.92), rgba(10, 15, 24, 0.96))",
              border: `1px solid ${statusTone.border}`,
              borderRadius: 10,
              padding: "10px 11px",
              marginBottom: 4,
            }}
          >
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8 }}>
              <span
                style={{
                  display: "inline-flex",
                  alignItems: "center",
                  gap: 6,
                  padding: "3px 8px",
                  borderRadius: 999,
                  background: statusTone.bg,
                  border: `1px solid ${statusTone.border}`,
                  fontSize: 10,
                  fontWeight: 700,
                  letterSpacing: 0.6,
                  color: "#f1f6fc",
                }}
              >
                <span style={{ width: 7, height: 7, borderRadius: "50%", background: statusTone.dot, display: "inline-block" }} />
                {statusTone.label}
              </span>
              <span style={{ fontFamily: "monospace", fontSize: 12, fontWeight: 700, color: st.live ? "#f1f6fc" : "#8b9cb3" }}>
                {st.live && st.started_at ? fmt(now - st.started_at) : "00:00:00"}
              </span>
            </div>

            <div style={{ display: "flex", flexWrap: "wrap", gap: 6, marginTop: 8, fontSize: 10.5, color: "#9eb3cc" }}>
              <span style={{ background: "rgba(20, 212, 180, 0.12)", color: "#43ecd0", padding: "2px 6px", borderRadius: 5, fontWeight: 600 }}>
                {st.recording ? "Local FLV" : plat?.label ?? st.platform} · {st.preset}
              </span>
              <span style={{ background: "rgba(255, 255, 255, 0.06)", padding: "2px 6px", borderRadius: 5 }}>
                {effectiveKbps}k CBR
              </span>
              <span
                style={{
                  background: st.mic
                    ? st.mic_muted
                      ? "rgba(255, 176, 32, 0.15)"
                      : "rgba(20, 212, 180, 0.12)"
                    : "rgba(255, 255, 255, 0.06)",
                  color: st.mic ? (st.mic_muted ? "#ffc252" : "#43ecd0") : "#8b9cb3",
                  padding: "2px 6px",
                  borderRadius: 5,
                }}
              >
                {!st.mic ? "Mic Off" : st.mic_muted ? "Mic Muted" : "Mic On"}
              </span>
              {!st.live && (
                <span
                  style={{
                    background: st.has_key[st.platform] || st.platform === "custom" || st.platform === "rumble"
                      ? "rgba(46, 204, 113, 0.14)"
                      : "rgba(255, 176, 32, 0.14)",
                    color: st.has_key[st.platform] || st.platform === "custom" || st.platform === "rumble"
                      ? "#6ee7a8"
                      : "#ffc252",
                    padding: "2px 6px",
                    borderRadius: 5,
                  }}
                >
                  {st.has_key[st.platform] ? "Key Ready" : st.platform === "custom" || st.platform === "rumble" ? "URL Mode" : "No Key"}
                </span>
              )}
            </div>

            {st.live && st.recording && st.recording_file && (
              <div style={{ marginTop: 6, fontSize: 10, color: "#9eb3cc", wordBreak: "break-all" }}>
                File: {st.recording_file.split("/").pop()}
              </div>
            )}

            {st.live && (
              <div style={{ marginTop: 8, paddingTop: 8, borderTop: "1px solid rgba(255, 255, 255, 0.08)" }}>
                {health.fps === undefined ? (
                  <div style={{ fontSize: 10.5, color: "#9eb3cc" }}>
                    {health.mode === "gst-launch" ? "Basic runner (gst-launch mode · telemetry unavailable)" : "Connecting telemetry…"}
                  </div>
                ) : (
                  <>
                    <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr 1fr", gap: 6 }}>
                      <div style={{ background: "rgba(255, 255, 255, 0.04)", borderRadius: 6, padding: "4px 6px", textAlign: "center" }}>
                        <div style={{ fontSize: 9, color: "#8b9cb3", letterSpacing: 0.5 }}>FPS</div>
                        <div style={{ fontSize: 12, fontWeight: 700, fontFamily: "monospace", color: "#f1f6fc" }}>{health.fps}</div>
                      </div>
                      <div style={{ background: "rgba(255, 255, 255, 0.04)", borderRadius: 6, padding: "4px 6px", textAlign: "center" }}>
                        <div style={{ fontSize: 9, color: "#8b9cb3", letterSpacing: 0.5 }}>KBPS</div>
                        <div style={{ fontSize: 12, fontWeight: 700, fontFamily: "monospace", color: (health.kbps ?? 1) === 0 ? "#ffb020" : "#43ecd0" }}>
                          {health.kbps}
                        </div>
                      </div>
                      <div style={{ background: "rgba(255, 255, 255, 0.04)", borderRadius: 6, padding: "4px 6px", textAlign: "center" }}>
                        <div style={{ fontSize: 9, color: "#8b9cb3", letterSpacing: 0.5 }}>DROP</div>
                        <div style={{ fontSize: 12, fontWeight: 700, fontFamily: "monospace", color: droppedTotal > 0 ? "#ffb020" : "#6ee7a8" }}>
                          {droppedTotal}
                        </div>
                      </div>
                    </div>
                    {hasStall && (
                      <div style={{ marginTop: 6, fontSize: 10.5, color: "#ffb020", fontWeight: 600 }}>
                        ⚠ Frame stall detected ({health.gap_ms ?? 0} ms) · dup {health.duplicated ?? 0}
                      </div>
                    )}
                  </>
                )}
              </div>
            )}
          </div>
        </PanelSectionRow>

        {st.error && (
          <PanelSectionRow>
            <div
              style={{
                background: "rgba(255, 59, 92, 0.14)",
                border: "1px solid rgba(255, 59, 92, 0.45)",
                borderRadius: 7,
                padding: "7px 9px",
                color: "#ff8c9e",
                fontSize: 11,
                lineHeight: 1.35,
              }}
            >
              {st.error}
            </div>
          </PanelSectionRow>
        )}

        <PanelSectionRow>
          <ButtonItem layout="below" disabled={busy} onClick={toggleLive}>
            <span style={{ display: "inline-flex", alignItems: "center", gap: 7, fontWeight: 700 }}>
              {st.live ? <FaStop /> : <FaBroadcastTower />}
              {busy ? "Working…" : st.live ? (st.recording ? "Stop Recording" : "Stop Stream") : "Go Live"}
            </span>
          </ButtonItem>
        </PanelSectionRow>

        {!st.live && (
          <PanelSectionRow>
            <ButtonItem layout="below" disabled={busy} onClick={handleStartRecording}>
              <span style={{ display: "inline-flex", alignItems: "center", gap: 7 }}>
                <FaCircle style={{ color: "#ff7243", fontSize: 10 }} />
                Record Locally (~/Videos)
              </span>
            </ButtonItem>
          </PanelSectionRow>
        )}

        {st.live && st.live_controls && (
          <PanelSectionRow>
            <ButtonItem layout="below" disabled={ctrlBusy} onClick={togglePause}>
              <span style={{ display: "inline-flex", alignItems: "center", gap: 7 }}>
                {st.paused ? <FaPlay /> : <FaPause />}
                {st.paused
                  ? "Resume"
                  : st.slate_capable
                  ? "Pause (BRB Slate + Mute)"
                  : st.pause_capable
                  ? "Pause (Privacy Blackout)"
                  : "Pause (Mute Audio)"}
              </span>
            </ButtonItem>
          </PanelSectionRow>
        )}

        {st.live && st.mic && (st.mic_mute_capable || st.live_controls) && (
          <PanelSectionRow>
            <ButtonItem layout="below" disabled={ctrlBusy} onClick={toggleMicMute}>
              <span style={{ display: "inline-flex", alignItems: "center", gap: 7 }}>
                {st.mic_muted ? <FaMicrophone /> : <FaMicrophoneSlash />}
                {st.mic_muted ? "Unmute Microphone" : "Mute Microphone"}
              </span>
            </ButtonItem>
          </PanelSectionRow>
        )}

        {st.live && !st.recording && (
          <PanelSectionRow>
            <ButtonItem layout="below" disabled={ctrlBusy} onClick={handleReloadAudio}>
              <span style={{ display: "inline-flex", alignItems: "center", gap: 7 }}>
                <FaHeadphones />
                Reload Audio (Headphone Hot-Swap)
              </span>
            </ButtonItem>
          </PanelSectionRow>
        )}

        {st.live && !st.live_controls && (
          <PanelSectionRow>
            <div style={{ fontSize: 10.5, color: "#8b9cb3", lineHeight: 1.35 }}>
              {st.mic_mute_capable
                ? "SteamOS pactl mic mute active · privacy pause & telemetry require PyGObject."
                : "Live mic mute & privacy pause require PyGObject (or pactl for mic mute)."}
            </div>
          </PanelSectionRow>
        )}

        <PanelSectionRow>
          <Focusable
            flow-children="row"
            style={{
              display: "grid",
              gridTemplateColumns: "repeat(4, 1fr)",
              gap: 4,
              marginTop: 2,
            }}
          >
            {TABS.map((t) => {
              const active = tab === t.id;
              return (
                <DialogButton
                  key={t.id}
                  onClick={() => setTab(t.id)}
                  style={{
                    minWidth: 0,
                    padding: "6px 2px",
                    fontSize: 11,
                    fontWeight: active ? 700 : 500,
                    borderRadius: 7,
                    background: active ? "rgba(20, 212, 180, 0.22)" : "rgba(255, 255, 255, 0.06)",
                    border: active ? "1px solid rgba(20, 212, 180, 0.65)" : "1px solid transparent",
                    color: active ? "#43ecd0" : "#c7d3e3",
                  }}
                >
                  {t.label}
                </DialogButton>
              );
            })}
          </Focusable>
        </PanelSectionRow>
      </PanelSection>

      {tab === "stream" && (
        <PanelSection title="Quality & Audio">
          <PanelSectionRow>
            <DropdownItem
              label="Video preset"
              disabled={st.live}
              rgOptions={st.presets.map((p) => ({ data: p, label: p }))}
              selectedOption={st.preset}
              onChange={(o) => update({ preset: o.data })}
            />
          </PanelSectionRow>
          <PanelSectionRow>
            <Field label="Target bitrate" description="Constant bitrate (CBR) · 2s keyframes">
              {`${effectiveKbps}k + 160k AAC`}
            </Field>
          </PanelSectionRow>
          <PanelSectionRow>
            <ToggleField
              label="Microphone"
              description={st.live ? (st.mic ? (st.mic_muted ? "Muted live" : "Active on stream") : "Off for this session") : "WebRTC noise suppression when available"}
              checked={st.mic}
              disabled={st.live}
              onChange={(v) => update({ mic: v })}
            />
          </PanelSectionRow>
          {st.mic && (
            <>
              <PanelSectionRow>
                <DropdownItem
                  label="Microphone input"
                  disabled={st.live}
                  rgOptions={micOptions}
                  selectedOption={st.mic_device ?? ""}
                  onChange={(o) => update({ mic_device: o.data })}
                />
              </PanelSectionRow>
              <PanelSectionRow>
                <ButtonItem layout="below" disabled={st.live} onClick={loadAudioDevices}>
                  <span style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
                    <FaSync /> Refresh Microphones ({mics.length})
                  </span>
                </ButtonItem>
              </PanelSectionRow>
            </>
          )}
          <PanelSectionRow>
            <SliderField
              label="Game volume"
              description={st.live && st.live_controls ? "Adjusts live on stream" : undefined}
              value={st.game_vol}
              min={0}
              max={100}
              step={5}
              showValue
              disabled={st.live && !st.live_controls}
              onChange={(v) => updateVolume("game", v)}
            />
          </PanelSectionRow>
          {st.mic && (
            <PanelSectionRow>
              <SliderField
                label="Mic gain (50% = normal)"
                description={st.live && st.live_controls ? "Adjusts live on stream" : undefined}
                value={st.mic_gain}
                min={0}
                max={100}
                step={5}
                showValue
                disabled={st.live && !st.live_controls}
                onChange={(v) => updateVolume("mic", v)}
              />
            </PanelSectionRow>
          )}
          <PanelSectionRow>
            <SliderField
              label={`A/V sync: ${st.av_offset > 0 ? "+" : ""}${st.av_offset} ms`}
              description="− = audio earlier (fix lagging audio), + = audio later"
              value={st.av_offset}
              min={-500}
              max={500}
              step={20}
              disabled={st.live}
              onChange={(v) => update({ av_offset: v })}
            />
          </PanelSectionRow>
          <PanelSectionRow>
            <TextField
              label="BRB pause slate message"
              value={pauseInput}
              onChange={(e) => setPauseInput(e.target.value)}
              onBlur={async () => {
                const r = await setPauseText(pauseInput);
                if (r.ok) setPauseInput(r.pause_text);
                await refresh();
              }}
            />
          </PanelSectionRow>
        </PanelSection>
      )}

      {tab === "help" && <GameHelpSection />}

      {tab === "setup" && (
        <PanelSection title="Destination & Key">
          <PanelSectionRow>
            <DropdownItem
              label="Platform"
              disabled={st.live}
              rgOptions={st.platforms.map((p) => ({ data: p.id, label: p.label }))}
              selectedOption={st.platform}
              onChange={(o) => update({ platform: o.data })}
            />
          </PanelSectionRow>
          {plat?.needs_url && (
            <PanelSectionRow>
              <TextField
                label="Server URL (rtmp:// or rtmps://)"
                description={plat.url_hint ? `Example: ${plat.url_hint}` : undefined}
                value={urlInput}
                disabled={st.live}
                onChange={(e) => setUrlInput(e.target.value)}
                onBlur={async () => {
                  const r = await setCustomUrl(st.platform, urlInput);
                  if (!r.ok && r.error) toaster.toast({ title: "Deck Live", body: r.error });
                  await refresh();
                }}
              />
            </PanelSectionRow>
          )}
          <PanelSectionRow>
            <TextField
              label={st.has_key[st.platform] ? "Stream key (saved · paste to replace)" : "Stream key"}
              bIsPassword
              value={keyInput}
              disabled={st.live}
              onChange={(e) => setKeyInput(e.target.value)}
            />
          </PanelSectionRow>
          <PanelSectionRow>
            <ButtonItem
              layout="below"
              disabled={!keyInput.trim() || st.live}
              onClick={async () => {
                await setStreamKey(st.platform, keyInput);
                setKeyInput("");
                toaster.toast({ title: "Deck Live", body: `Stream key saved for ${plat?.label ?? st.platform}` });
                await refresh();
              }}
            >
              <span style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
                <FaKey /> Save Stream Key
              </span>
            </ButtonItem>
          </PanelSectionRow>
          {st.has_key[st.platform] && (
            <PanelSectionRow>
              <ButtonItem
                layout="below"
                disabled={st.live}
                onClick={async () => {
                  await clearStreamKey(st.platform);
                  setKeyInput("");
                  toaster.toast({ title: "Deck Live", body: `Cleared saved key for ${plat?.label ?? st.platform}` });
                  await refresh();
                }}
              >
                <span style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
                  <FaTrash /> Clear Saved Key
                </span>
              </ButtonItem>
            </PanelSectionRow>
          )}
          <PanelSectionRow>
            <ToggleField
              label="In-game stream health alerts"
              description="Toast alerts on stream drop, reconnect, or sustained stalls"
              checked={st.alerts_enabled ?? true}
              onChange={async (v) => {
                setSt({ ...st, alerts_enabled: v });
                await setAlertsEnabled(v);
              }}
            />
          </PanelSectionRow>
          <PanelSectionRow>
            <div
              style={{
                background: "rgba(20, 212, 180, 0.08)",
                border: "1px solid rgba(20, 212, 180, 0.25)",
                borderRadius: 7,
                padding: "7px 9px",
                fontSize: 10.5,
                color: "#9eb3cc",
                lineHeight: 1.4,
              }}
            >
              Keys are stored locally only (<code style={{ color: "#43ecd0" }}>mode 0600</code>), redacted from all logs, and passed over stdin — never on the command line.
            </div>
          </PanelSectionRow>
        </PanelSection>
      )}

      {tab === "diag" && (
        <PanelSection title="Diagnostics">
          <PanelSectionRow>
            <Field label="Plugin version" description={`Deck Live ${st.version ?? "2.3.0"} · VetTV Studios`} />
          </PanelSectionRow>
          <PanelSectionRow>
            <ButtonItem
              layout="below"
              disabled={diagBusy || st.live}
              onClick={async () => {
                setDiagBusy(true);
                setDiag(null);
                try {
                  setDiag(await runDiagnostics());
                } finally {
                  setDiagBusy(false);
                }
              }}
            >
              <span style={{ display: "inline-flex", alignItems: "center", gap: 7 }}>
                <FaStethoscope />
                {diagBusy ? "Recording 20s test…" : "Run Diagnostics (20s test)"}
              </span>
            </ButtonItem>
          </PanelSectionRow>
          {diag && (
            <PanelSectionRow>
              <div
                style={{
                  background: "rgba(12, 19, 30, 0.9)",
                  border: `1px solid ${diag.ok ? "rgba(110, 231, 168, 0.45)" : "rgba(255, 92, 102, 0.5)"}`,
                  borderRadius: 8,
                  padding: "9px 10px",
                  fontSize: 11,
                  lineHeight: 1.45,
                  wordBreak: "break-word",
                }}
              >
                <div
                  style={{
                    display: "flex",
                    alignItems: "center",
                    gap: 6,
                    color: diag.ok ? "#6ee7a8" : "#ff7b8a",
                    fontWeight: 700,
                    marginBottom: 6,
                  }}
                >
                  {diag.ok ? <FaCheckCircle /> : <FaExclamationTriangle />}
                  <span>{diag.ok ? "Capture test passed" : diag.error || "Test failed"}</span>
                </div>

                {(diag.warnings ?? []).map((w, i) => (
                  <div
                    key={i}
                    style={{
                      background: "rgba(255, 176, 32, 0.14)",
                      color: "#ffc252",
                      padding: "4px 6px",
                      borderRadius: 5,
                      marginBottom: 5,
                      fontSize: 10.5,
                    }}
                  >
                    ⚠ {w}
                  </div>
                ))}

                <div><strong>Capture:</strong> {diag.node ?? "not found"}</div>
                <div><strong>Encoder:</strong> {diag.encoder ?? "none"} ({diag.mode ?? "?"})</div>
                <div>
                  <strong>Frames:</strong> {diag.frames ?? "n/a"} / {diag.expected_frames ?? "?"} · max gap {diag.max_gap_ms ?? "n/a"} ms
                </div>
                <div>
                  <strong>Pacing:</strong> {diag.src_fps ?? "n/a"} src fps · dup {diag.duplicated ?? "n/a"} · drop {diag.dropped ?? "n/a"}
                </div>
                <div>
                  <strong>Duration:</strong> {diag.file_duration ?? "n/a"} s / {diag.wall_seconds ?? "n/a"} s wall · A/V {diag.av_offset ?? 0} ms
                </div>
                <div><strong>Game audio:</strong> {diag.game_source ?? "—"}</div>
                <div><strong>Mic:</strong> {diag.mic_source ?? "—"}</div>
                <div style={{ color: diag.game_peak_db == null || diag.game_peak_db < -60 ? "#ffc252" : "#6ee7a8" }}>
                  <strong>Audio peak:</strong> {diag.game_peak_db == null ? "no data" : `${diag.game_peak_db} dB`}
                  {diag.game_peak_db != null && diag.game_peak_db < -60 ? " (silent?)" : ""}
                </div>
                {diag.ingest_check && (
                  <div style={{ marginTop: 4, color: diag.ingest_check.ok ? "#6ee7a8" : "#ff7b8a" }}>
                    <strong>Ingest:</strong>{" "}
                    {diag.ingest_check.ok
                      ? `${diag.ingest_check.host}:${diag.ingest_check.port} (${diag.ingest_check.tls ? "RTMPS" : "RTMP"}) · ${diag.ingest_check.rtt_ms} ms`
                      : `Unreachable (${diag.ingest_check.error || "failed"})`}
                  </div>
                )}
                {diag.recommendation && (
                  <div
                    style={{
                      marginTop: 6,
                      padding: "5px 7px",
                      borderRadius: 6,
                      background: diag.recommendation.change ? "rgba(20, 212, 180, 0.14)" : "rgba(255, 255, 255, 0.05)",
                      color: diag.recommendation.change ? "#43ecd0" : "#c7d3e3",
                      fontSize: 10.5,
                    }}
                  >
                    <strong>Preset tip:</strong> {diag.recommendation.reason}
                  </div>
                )}
                {diag.file && (
                  <div style={{ marginTop: 4, opacity: 0.8 }}>
                    File: {diag.file} ({Math.round(diag.size / 1024)} KB)
                  </div>
                )}
                {diag.nodes.length > 0 && (
                  <div style={{ marginTop: 4, opacity: 0.75, fontSize: 10 }}>Sources: {diag.nodes.join("; ")}</div>
                )}
                <div style={{ marginTop: 4, opacity: 0.75, fontSize: 10 }}>
                  OK: {Object.keys(diag.elements).filter((k) => diag.elements[k]).join(", ") || "—"}
                </div>
                <div style={{ opacity: 0.75, fontSize: 10 }}>
                  Missing: {Object.keys(diag.elements).filter((k) => !diag.elements[k]).join(", ") || "—"}
                </div>
              </div>
            </PanelSectionRow>
          )}
          {diag?.recommendation?.change && (
            <PanelSectionRow>
              <ButtonItem
                layout="below"
                disabled={st.live}
                onClick={async () => {
                  const nextPreset = diag.recommendation?.preset;
                  if (!nextPreset) return;
                  await update({ preset: nextPreset });
                  toaster.toast({ title: "Deck Live", body: `Preset updated to ${nextPreset}` });
                }}
              >
                Apply Recommended Preset ({diag.recommendation.preset})
              </ButtonItem>
            </PanelSectionRow>
          )}
          <PanelSectionRow>
            <div style={{ display: "flex", gap: 10, fontSize: 10.5, color: "#8b9cb3", alignItems: "center" }}>
              <FaSlidersH />
              <span>Use Audio tab for mic picker &amp; BRB slate; Setup tab for Kick, Rumble &amp; Custom RTMP.</span>
            </div>
          </PanelSectionRow>
        </PanelSection>
      )}
    </>
  );
}

export default definePlugin(() => {
  const unregisterPrefetch = registerGameHelpPrefetch();
  return {
    name: "Deck Live",
    titleView: (
      <div className={staticClasses.Title} style={{ display: "flex", alignItems: "center", gap: 8 }}>
        <FaBroadcastTower style={{ color: "#14d4b4" }} />
        <span>Deck Live</span>
      </div>
    ),
    content: <Content />,
    icon: <FaBroadcastTower />,
    onDismount() {
      unregisterPrefetch();
    },
  };
});
