import type { Config } from "tailwindcss";

// ATLAS design tokens. Semantic colours carry meaning and are never used decoratively:
//   verified=green, uncertain=amber, anomaly/critical=red, accent=cyan/blue.
export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        void: "#05070a",
        ink: { 900: "#080b0f", 800: "#0c1117", 700: "#111820", 600: "#18212b", 500: "#222d39" },
        line: { DEFAULT: "#1d2733", strong: "#2c3a4a" },
        fg: { DEFAULT: "#c8d3de", dim: "#8696a7", faint: "#5a6a7a" },
        cyan: { atlas: "#2dd4ee" },
        blue: { atlas: "#4c8dff" },
        verified: "#34d399",
        uncertain: "#f5a524",
        anomaly: "#f0505c",
        simulated: "#a78bfa",
      },
      fontFamily: {
        sans: ["Inter", "ui-sans-serif", "system-ui", "-apple-system", "Segoe UI", "sans-serif"],
        mono: ["JetBrains Mono", "ui-monospace", "SFMono-Regular", "Menlo", "Consolas", "monospace"],
      },
      keyframes: {
        pulseDot: { "0%,100%": { opacity: "1" }, "50%": { opacity: "0.35" } },
        fadeIn: { from: { opacity: "0", transform: "translateY(3px)" }, to: { opacity: "1", transform: "none" } },
      },
      animation: { pulseDot: "pulseDot 2s ease-in-out infinite", fadeIn: "fadeIn .25s ease-out both" },
    },
  },
  plugins: [],
} satisfies Config;
