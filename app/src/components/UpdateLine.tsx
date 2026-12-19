/** "FTC CAD 0.1.1 is available · Download", in the top bar and in the settings. */
export function UpdateLine({ version, onDownload }: { version: string; onDownload: (version: string) => void }) {
  return (
    <>
      FTC CAD {version} is available ·{" "}
      <button type="button" className="link" onClick={() => onDownload(version)}>
        Download
      </button>
    </>
  );
}
