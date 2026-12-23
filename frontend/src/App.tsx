import GuidedGPXWorkflow from "./components/GuidedGPXWorkflow";

export default function App() {
  return (
    <div className="site-shell">
      <a className="skip-link" href="#workflow">Skip to GPX workflow</a>
      <header className="site-header">
        <div className="site-header-inner">
          <div className="brand-lockup">
            <img className="brand-logo" src="/TRAILONE_GPX_APP_ICON_APPROVED_v1.0.0.png" alt="TrailOne GPX Toolkit app icon" width="72" height="72" />
            <div className="brand-words">
              <span className="brand-name">TrailOne</span>
              <span className="brand-subtitle">GPX TOOLKIT / TRAIL PROCESSING</span>
            </div>
          </div>
        </div>
      </header>
      <main id="workflow" className="app-container">
        <div className="heading-block">
          <div>
            <h1>Process a GPX track</h1>
            <p className="intro">Import, validate, configure, generate, review, and export waypoints without altering the source route geometry.</p>
          </div>
        </div>
        <GuidedGPXWorkflow />
        <footer className="site-footer">
          <span>TrailOne GPX Toolkit</span>
          <span>Navigation data requires independent field verification.</span>
        </footer>
      </main>
    </div>
  );
}
