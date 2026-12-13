import { useEffect, useState } from "react";
import { open } from "@tauri-apps/plugin-dialog";
import { getModelsDir, setModelsDir, type ModelsDirState } from "@/lib/desktop";
export function ModelsDirSetting() {
  const [current, setCurrent] = useState<ModelsDirState | null>(null);
  const [pending, setPending] = useState<{ path: string | null } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    void getModelsDir()
      .then((v) => {
        if (live) setCurrent(v);
      })
      .catch((e) => {
        if (live) setError(String(e));
      });
    return () => {
      live = false;
    };
  }, []);
  const choose = async () => {
    const p = await open({
      directory: true,
      multiple: false,
      title: "Choose models folder",
    });
    if (typeof p === "string") setPending({ path: p });
  };
  const confirm = async () => {
    if (!pending) return;
    setBusy(true);
    try {
      await setModelsDir(pending.path);
      setCurrent(await getModelsDir());
      setPending(null);
      setError(null);
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <section className="settings-section">
      <h2>Models folder</h2>
      <p>
        {current
          ? `${current.path}${current.is_default ? " (default)" : ""}`
          : "Loading…"}
      </p>
      <button
        type="button"
        className="button secondary"
        disabled={busy}
        onClick={() => void choose()}
      >
        Choose folder…
      </button>
      <button
        type="button"
        className="button secondary"
        disabled={busy}
        onClick={() => setPending({ path: null })}
      >
        Use default
      </button>
      {pending && (
        <div role="dialog" aria-label="Change models folder">
          <p>
            Changing the models folder restarts the engine. Running jobs stop
            and can be retried. Models already downloaded stay in the old
            folder; move them yourself or install them again.
          </p>
          <button type="button" disabled={busy} onClick={() => void confirm()}>
            Change folder
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={() => setPending(null)}
          >
            Cancel
          </button>
        </div>
      )}
      {error && <p role="alert">{error}</p>}
    </section>
  );
}
