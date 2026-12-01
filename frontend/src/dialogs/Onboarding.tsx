
// ---------- Onboarding ----------
export function Onboarding({ onClose }: { onClose: () => void }) {
  return (
    <div className="scrim" onClick={onClose}>
      <div className="card modal pad stack fadein" onClick={(e) => e.stopPropagation()} style={{ maxWidth: 470 }}>
        <div className="between"><b>👋 Welcome to AIWerkstatt</b><button className="chip" onClick={onClose}>✕</button></div>
        <ol className="stack" style={{ paddingLeft: '1.1rem', gap: '.5rem', margin: 0 }}>
          <li><b>Connect a provider.</b> Open <b>⚙️ Providers</b> and add a Claude, OpenAI or Gemini key — or just use the zero-key <b>Demo</b>.</li>
          <li><b>Create a project.</b> Give it a name and a first idea; the agent starts building right away.</li>
          <li><b>Chat with it.</b> Follow up in plain words, watch the live activity, open the app it builds.</li>
          <li><b>Publish when ready.</b> Leak-scan a project and push it to GitHub — or download it as a zip — from its page.</li>
        </ol>
        <button className="btn primary" onClick={onClose}>Let's go 🚀</button>
      </div>
    </div>
  )
}

