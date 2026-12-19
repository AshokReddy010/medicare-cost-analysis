import { Route, Routes } from "react-router-dom";
import Masthead from "./components/Masthead";
import Desk from "./pages/Desk";
import Dossier from "./pages/Dossier";
import Method from "./pages/Method";
import Study from "./pages/Study";
import DataPage from "./pages/Data";
import NotFound from "./pages/NotFound";

export default function App() {
  return (
    <>
      <a className="skip" href="#main">Skip to content</a>
      <Masthead />
      <main id="main">
        <Routes>
          <Route path="/" element={<Desk />} />
          <Route path="/prescriber/:id" element={<Dossier />} />
          <Route path="/method" element={<Method />} />
          <Route path="/study" element={<Study />} />
          <Route path="/data" element={<DataPage />} />
          <Route path="*" element={<NotFound />} />
        </Routes>
      </main>
      <footer className="foot">
        <div>
          <span>
            Public CMS Medicare Part D, Open Payments and OIG LEIE data. Prescribers appear under pseudonyms; an outlier is a
            reason to look, never a finding of wrongdoing.
          </span>
          <span>
            <a href="https://github.com/AshokReddy010/medicare-cost-analysis">Source on GitHub</a>{" "}&nbsp; <a href="/docs">API reference</a>
          </span>
        </div>
      </footer>
    </>
  );
}
