import "./style/normal.css";
import "./style/App.css";
import Login from "./pages/Login";
import React from 'react'
import { Route, Routes, useLocation } from "react-router-dom";

import Prompting from "./pages/Prompting/Prompting";
import Introduction from "./pages/Introduction/Introduction";
import Header from "./pages/Header";
import PrivacyPolicy from "./misc/PrivacyPolicy";
import Imprint from "./misc/Imprint";
import TermOfUse from "./misc/TermOfUse";

// Pages with NavbarMenu render the language switch inside the navbar.
const NAVBAR_PAGES = ["/introduction", "/prompting"];

function App() {
  const { pathname } = useLocation();
  return (
    <div className="App">
        {!NAVBAR_PAGES.includes(pathname) && <Header />}
        <Routes>
          <Route path="/introduction" element={<Introduction />} />
          <Route path="/prompting" element={<Prompting />} />
          <Route path="/" element={<Login />} />
          <Route path="/imprint" element={<Imprint />} />
          <Route path="/privacy-policy" element={<PrivacyPolicy />} />
          <Route path="/term-of-use" element={<TermOfUse />} />
        </Routes>
    </div>
  );
}

export default App;
