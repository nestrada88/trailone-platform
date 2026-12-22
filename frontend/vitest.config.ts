import { defineConfig, mergeConfig } from "vitest/config";
import viteConfig from "./vite.config";

export default mergeConfig(
  viteConfig,
  defineConfig({
    test: {
      environment: "jsdom",
      include: ["src/**/*.test.{ts,tsx}"],
      restoreMocks: true,
      // Vitest empties CSS by default; the look-and-feel tests read the real stylesheet.
      css: { include: [/src\/styles\.css/] }
    }
  })
);
