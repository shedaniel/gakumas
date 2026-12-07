import { useEffect, useState } from "react";
import { webCodecsSupport } from "@/lib/decoders";
import { Segmented, SwitchRow } from "@/components/common";
import { Slider } from "@/components/ui/slider";
import { CODEC_LABEL, type Codec, type StreamSettings } from "@/lib/proto";

function useCodecSupport() {
  const [support, setSupport] = useState({ hevc: false, vp9: false });
  useEffect(() => {
    let live = true;
    void webCodecsSupport().then((s) => live && setSupport(s));
    return () => {
      live = false;
    };
  }, []);
  return support;
}

function SliderRow({
  label,
  value,
  min,
  max,
  step,
  format,
  onCommit,
}: {
  label: string;
  value: number;
  min: number;
  max: number;
  step: number;
  format: (v: number) => string;
  onCommit: (v: number) => void;
}) {
  const [draft, setDraft] = useState(value);
  useEffect(() => setDraft(value), [value]);
  return (
    <div className="grid gap-2 text-[13px]">
      <div className="flex justify-between">
        <span>{label}</span>
        <span className="text-muted-foreground tabular-nums">{format(draft)}</span>
      </div>
      <Slider
        aria-label={label}
        min={min}
        max={max}
        step={step}
        value={[draft]}
        onValueChange={([v]) => setDraft(v)}
        onValueCommit={([v]) => v !== value && onCommit(v)}
      />
    </div>
  );
}

export const rate = (k: number) => (k >= 1000 ? `${(k / 1000).toFixed(1)} Mbps` : `${k} kbps`);
export const qPercent = (q: number) => `${Math.round(((31 - q) / 29) * 100)}%`;

export function StreamSettingsForm({
  settings: s,
  onChange: set,
}: {
  settings: StreamSettings;
  onChange: (patch: Partial<StreamSettings>) => void;
}) {
  const support = useCodecSupport();
  const codecs: Codec[] = ["h264", "hevc", "vp9", "jpeg"];
  return (
    <div className="grid gap-3.5">
      <Segmented
        label="Codec"
        value={s.codec}
        onChange={(codec) => set({ codec })}
        options={codecs.map((c) => ({
          value: c,
          label: CODEC_LABEL[c],
          disabled: (c === "hevc" || c === "vp9") && !support[c] && s.codec !== c,
        }))}
      />
      {s.codec !== "jpeg" ? (
        <SliderRow
          label={s.auto ? "Max bitrate" : "Bitrate"}
          value={s.bitrateKbps}
          min={300}
          max={8000}
          step={100}
          format={rate}
          onCommit={(bitrateKbps) => set({ bitrateKbps })}
        />
      ) : (
        <SliderRow
          label="Quality"
          value={33 - s.jpegQuality}
          min={2}
          max={31}
          step={1}
          format={(v) => qPercent(33 - v)}
          onCommit={(v) => set({ jpegQuality: 33 - v })}
        />
      )}
      <Segmented
        label="Frame rate"
        value={String(s.fps)}
        onChange={(v) => set({ fps: Number(v) })}
        options={[
          { value: "15", label: "15 fps" },
          { value: "30", label: "30 fps" },
          { value: "60", label: "60 fps" },
        ]}
      />
      <Segmented
        label="Scale"
        value={String(s.scale)}
        onChange={(v) => set({ scale: Number(v) })}
        options={[
          { value: "1", label: "100%" },
          { value: "0.75", label: "75%" },
          { value: "0.5", label: "50%" },
        ]}
      />
      <SwitchRow id="stream-auto" label="Adaptive" checked={s.auto} onChange={(auto) => set({ auto })} />
    </div>
  );
}
