import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Button as B } from "./components/ui/button";

const options = {
  gemini: {
    label: "Gemini",
    url: "https://aistudio.google.com/apikey",
    models: ["gemini-2.5-flash", "gemini-2.5-pro", "gemini-2.5-flash-lite"],
  },
  groq: {
    label: "Groq",
    url: "https://console.groq.com/keys",
    models: [
      "llama-3.3-70b-versatile",
      "llama-3.1-8b-instant",
      "openai/gpt-oss-120b",
    ],
  },
};
type Provider = keyof typeof options;
type Purpose = "general" | "coding";
type Model = { provider: Provider; model: string };
type Settings = Partial<Record<Purpose, Model>>;
const url = "/api/me/models";
function description(item: Model) {
  return options[item.provider].label + " · " + item.model;
}
export function Models({ csrf }: { csrf: string }) {
  const query = useQuery<Settings>({
    queryKey: [url],
    queryFn: async () => {
      const r = await fetch(url);
      if (!r.ok)
        throw Error("Could not load your AI settings. Refresh to retry.");
      return r.json();
    },
  });
  if (query.error) return <p role="alert">{query.error.message}</p>;
  if (!query.data) return <section>Loading AI settings…</section>;
  const settings = query.data;
  return (
    <section className="review">
      <h2>AI providers</h2>
      <p>
        Keys are encrypted on the server and linked to your GitHub account. Only
        send code you can share. Your provider may charge for requests.
      </p>
      {(["general", "coding"] as const).map((purpose) => (
        <ModelForm
          key={purpose}
          csrf={csrf}
          purpose={purpose}
          saved={settings[purpose]}
          general={settings.general}
        />
      ))}
    </section>
  );
}
function ModelForm({
  purpose,
  saved,
  general,
  csrf,
}: {
  purpose: Purpose;
  saved?: Model;
  general?: Model;
  csrf: string;
}) {
  const qc = useQueryClient();
  const [provider, choose] = useState<Provider>(saved?.provider || "gemini");
  const [model, setModel] = useState(
    saved?.model || options[provider].models[0],
  );
  const [pending, busy] = useState(false);
  const [message, notify] = useState("");
  const [error, fail] = useState("");
  const coding = purpose === "coding";
  const title = coding ? "Coding agent" : "General AI";
  const reuse = provider === saved?.provider;
  async function submit(form?: HTMLFormElement) {
    if (
      !form &&
      !confirm(
        "Remove the saved " +
          title +
          " key and model? " +
          (coding
            ? "The coding agent will use General AI."
            : "Any separate coding key will stay active."),
      )
    )
      return;
    busy(true);
    notify("");
    fail("");
    try {
      const input = form?.querySelector("input[type=password]") as
        HTMLInputElement | undefined;
      const response = await fetch(url + "/" + purpose, {
        method: form ? "PUT" : "DELETE",
        headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf },
        body: form
          ? JSON.stringify({ provider, model: model.trim(), key: input?.value })
          : undefined,
      });
      if (!response.ok)
        throw Error(
          (await response.json()).detail || "Unable to update AI settings.",
        );
      if (input) input.value = "";
      await qc.invalidateQueries({ queryKey: [url] });
      qc.removeQueries({
        predicate: (q) =>
          q.queryKey.includes("sources") ||
          String(q.queryKey[0]).includes("/review?"),
      });
      notify(
        form
          ? "Settings saved. The provider checks your key on the first request."
          : "Saved key removed.",
      );
    } catch (e) {
      fail(e instanceof Error ? e.message : "Could not update settings.");
    } finally {
      busy(false);
    }
  }
  return (
    <article>
      <h3>{title}</h3>
      <p>
        {coding
          ? "Patch drafts and approved coding runs"
          : "Issue analysis, planning and pull request reviews"}
      </p>
      <p>
        <strong>
          {saved
            ? description(saved)
            : coding && general
              ? "Using General AI · " + description(general)
              : coding
                ? "Uses General AI by default"
                : "No personal key saved"}
        </strong>
      </p>
      <form
        aria-label={title}
        autoComplete="off"
        onSubmit={(e) => {
          e.preventDefault();
          submit(e.currentTarget);
        }}
        onChange={() => {
          notify("");
          fail("");
        }}
      >
        <fieldset disabled={pending}>
          <label>
            Provider
            <select
              value={provider}
              onChange={(e) => {
                const v = e.target.value as Provider;
                choose(v);
                setModel(
                  saved?.provider === v ? saved.model : options[v].models[0],
                );
              }}
            >
              <option value="gemini">Gemini</option>
              <option value="groq">Groq</option>
            </select>
          </label>
          <label>
            Model ID
            <input
              list={purpose + "-models"}
              value={model}
              maxLength={120}
              required
              onChange={(e) => setModel(e.target.value)}
            />
          </label>
          <datalist id={purpose + "-models"}>
            {options[provider].models.map((m) => (
              <option value={m} key={m} />
            ))}
          </datalist>
          <small>
            Choose a suggestion or enter a model ID available to your account.
          </small>
          <label>
            API key
            <input
              key={provider}
              type="password"
              autoComplete="new-password"
              required={!reuse}
              maxLength={512}
              minLength={12}
              placeholder={
                reuse
                  ? "Leave blank to keep saved key"
                  : "Paste your " + options[provider].label + " key"
              }
            />
          </label>
          <a
            className="text-indigo-700 underline"
            href={options[provider].url}
            target="_blank"
            rel="noreferrer"
          >
            Get a {options[provider].label} key ↗
          </a>
          <div className="actions">
            <B type="submit">
              {pending
                ? "Updating…"
                : coding
                  ? "Save coding model"
                  : "Save general model"}
            </B>
            {saved && (
              <B type="button" variant="danger" onClick={() => submit()}>
                Remove key
              </B>
            )}
          </div>
        </fieldset>
      </form>
      {error && <p role="alert">{error}</p>}
      {message && <p role="status">{message}</p>}
    </article>
  );
}
