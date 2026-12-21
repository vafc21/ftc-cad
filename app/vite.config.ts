import react from "@vitejs/plugin-react";
import { playwright } from "@vitest/browser-playwright";
import { defineConfig } from "vitest/config";

/** Tests of the screen and of 3D drawing need a real browser. */
const IN_CHROME = ["src/**/*.test.tsx", "src/view/**/*.test.ts"];
/** The port of the browser that runs those tests. */
const TEST_PORT = Number(process.env.FTCCAD_TEST_PORT) || undefined;

export default defineConfig({
  plugins: [react()],
  clearScreen: false, // keeps the messages of Tauri and Cargo on screen
  server: { port: 1420, strictPort: true, watch: { ignored: ["**/src-tauri/**"] } },
  build: { chunkSizeWarningLimit: 2000 }, // in kB; the files are on the same computer
  // Makes Vite look for all dependencies at the start. Found later, while tests run, they are
  // bundled again, and two copies of three.js don't know each other's objects.
  optimizeDeps: { entries: ["src/**/*.{ts,tsx}"] },
  test: {
    projects: [
      {
        extends: true,
        test: { name: "plain", include: ["src/**/*.test.ts"], exclude: IN_CHROME },
      },
      {
        extends: true,
        test: {
          name: "chrome",
          include: IN_CHROME,
          browser: {
            enabled: true,
            headless: true,
            screenshotFailures: false,
            viewport: { width: 1366, height: 768 },
            // Vitest's own port unless FTCCAD_TEST_PORT is set: test runs in two worktrees at once need two.
            api: TEST_PORT ? { port: TEST_PORT, strictPort: true } : undefined,
            instances: [{ browser: "chromium" }],
            provider: playwright({
              // The installed Chrome, so that no browser is downloaded. It draws without the
              // graphics card, so that pictures are the same on every computer. The page around the
              // 3D view is put together by the processor, not by SwiftShader: there the blur behind a
              // dialog is so slow that 3D tests running at the same time wait past their time limit.
              launchOptions: {
                channel: "chrome",
                args: ["--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--disable-gpu-compositing"],
              },
            }),
            commands: {
              /** Switches the system setting for light or dark. */
              setTheme: ({ page }, colorScheme: "light" | "dark") => page.emulateMedia({ colorScheme }),
              /** Switches a Windows contrast theme on or off. */
              setForcedColors: ({ page }, forcedColors: "active" | "none") => page.emulateMedia({ forcedColors }),
            },
          },
        },
      },
    ],
  },
});
