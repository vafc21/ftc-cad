import react from "@vitejs/plugin-react";
import { playwright } from "@vitest/browser-playwright";
import { defineConfig } from "vitest/config";

/** Tests of the screen and of 3D drawing need a real browser. */
const IN_CHROME = ["src/**/*.test.tsx", "src/view/**/*.test.ts"];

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
            instances: [{ browser: "chromium" }],
            provider: playwright({
              // The installed Chrome, so that no browser is downloaded. It draws without the
              // graphics card, so that pictures are the same on every computer.
              launchOptions: {
                channel: "chrome",
                args: ["--use-angle=swiftshader", "--enable-unsafe-swiftshader"],
              },
            }),
            commands: {
              /** Switches the system setting for light or dark. */
              setTheme: ({ page }, colorScheme: "light" | "dark") => page.emulateMedia({ colorScheme }),
            },
          },
        },
      },
    ],
  },
});
