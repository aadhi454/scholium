import type { Config } from "tailwindcss";

const config: Config = {
  content: [
    "./src/pages/**/*.{js,ts,jsx,tsx,mdx}",
    "./src/components/**/*.{js,ts,jsx,tsx,mdx}",
    "./src/app/**/*.{js,ts,jsx,tsx,mdx}",
  ],
  theme: {
    extend: {
      colors: {
        paper: "#FAFAF8",
        stone: "#F3F4F2",
        ink: {
          primary: "#111827",
          secondary: "#4B5563",
          muted: "#6B7280",
        },
        oxford: {
          DEFAULT: "#3730A3",
          hover: "#312E81",
          tint: "#EEF2FF",
        },
        sage: {
          DEFAULT: "#047857",
          bg: "#ECFDF5",
        },
        ochre: {
          DEFAULT: "#B45309",
          bg: "#FFFBEB",
        },
        crimson: {
          DEFAULT: "#B91C1C",
          bg: "#FEF2F2",
        },
      },
      fontFamily: {
        sans: ["var(--font-inter)", "system-ui", "sans-serif"],
        serif: ["var(--font-serif)", "Georgia", "serif"],
        mono: ["var(--font-mono)", "ui-monospace", "monospace"],
      },
    },
  },
  plugins: [],
};

export default config;
