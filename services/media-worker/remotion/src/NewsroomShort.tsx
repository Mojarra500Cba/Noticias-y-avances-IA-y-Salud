import React from "react";

export interface StoryboardScene {
  scene_id: number;
  start_seconds: number;
  end_seconds: number;
  text: string;
  cintillo?: string | null;
}

export interface NewsroomShortProps {
  title: string;
  scenes: StoryboardScene[];
  euAiActLabel?: string;
  brandName?: string;
}

/**
 * Minimal Remotion composition blueprint driven by `storyboard.json`.
 * Preserves safe UI margins for YouTube Shorts, Instagram Reels, and TikTok.
 */
export const NewsroomShort: React.FC<NewsroomShortProps> = ({
  title,
  scenes,
  euAiActLabel = "Voz humana propia · Gráficos originales",
  brandName = "AI & Medical Newsroom",
}) => {
  const leadBadge = scenes[0]?.cintillo ?? "FUENTE PRIMARIA OFICIAL";

  return (
    <div
      style={{
        width: 1080,
        height: 1920,
        background: "linear-gradient(160deg, #0b1f22 0%, #113136 100%)",
        color: "#f1f5f9",
        fontFamily: "DejaVu Sans, sans-serif",
        display: "flex",
        flexDirection: "column",
        justifyContent: "space-between",
        padding: "140px 80px 260px",
      }}
    >
      <div>
        <div
          style={{
            display: "inline-block",
            padding: "14px 28px",
            borderRadius: 999,
            background: leadBadge.includes("PREPRINT") ? "#7c2d12" : "#064e3b",
            color: "#ffffff",
            fontSize: 28,
            fontWeight: 700,
          }}
        >
          {leadBadge}
        </div>
        <h1 style={{ fontSize: 64, lineHeight: 1.15, marginTop: 40 }}>{title}</h1>
      </div>

      <div style={{ fontSize: 40, lineHeight: 1.4, color: "#cbd5e1" }}>
        {scenes[0]?.text ?? ""}
      </div>

      <div style={{ fontSize: 26, color: "#9db2b6" }}>
        {brandName} · {euAiActLabel}
      </div>
    </div>
  );
};
