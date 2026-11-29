import React, { useState, useEffect } from "react";
import { useLocation } from 'react-router-dom';
import { useTranslation } from "react-i18next";
import Header from "../../pages/Header";
import Container from 'react-bootstrap/Container';
import Nav from 'react-bootstrap/Nav';
import Navbar from 'react-bootstrap/Navbar';
import Form from 'react-bootstrap/Form'
import '../../style/NavbarMenu.css'
import { API_BASE } from '../../config';

const NavbarMenu = () => {
  const { t, i18n } = useTranslation();
  const location = useLocation();
  const [selectedModel, setSelectedModel] = useState(localStorage.getItem('selectedModel') || '');
  const [models, setModels] = useState([]);
  // Agent design used by the backend: supervisor, swarm, plan-and-execute or deep agent.
  const [mode, setMode] = useState(localStorage.getItem('agentMode') || 'supervisor');
  // Human-in-the-loop: ask before every query (expensive ones always ask).
  const [reviewSql, setReviewSql] = useState(localStorage.getItem('reviewSql') === 'true');
  const handleReviewChange = (e) => {
    setReviewSql(e.target.checked);
    localStorage.setItem('reviewSql', String(e.target.checked));
  };
  const handleModeChange = (e) => {
    setMode(e.target.value);
    localStorage.setItem('agentMode', e.target.value);
  };
  const isActive = (path) => {
    return location.pathname === path;
  };

  // The backend owns the list of models (backend/app/config.py -> llm_models).
  useEffect(() => {
    fetch(`${API_BASE}/models`)
      .then((r) => r.json())
      .then(({ models: available, default: fallback }) => {
        setModels(available);
        const stored = localStorage.getItem('selectedModel');
        const model = available.includes(stored) ? stored : fallback;
        setSelectedModel(model);
        localStorage.setItem('selectedModel', model);
      })
      .catch((e) => console.warn('Could not load models', e));
  }, []);

  const handleModelChange = (e) => {
    const modelValue = e.target.value;
    setSelectedModel(modelValue);
    localStorage.setItem('selectedModel', modelValue);
  };

  return (
    <>
      <Navbar collapseOnSelect expand="lg" className="bg-body-tertiary topHeader">
        <Container fluid className='topHeaderContainer'>
          <Header />
          <br />
          <br />
          <Navbar.Toggle aria-controls="responsive-navbar-nav" />
          <Navbar.Collapse id="responsive-navbar-nav">
            <Nav className="me-auto">
              <Nav.Item>
                <a href="#/introduction" className={`nav-link ${isActive('/introduction') ? 'active' : ''}`}>{t("menu1_name")}</a>
              </Nav.Item>
              <Nav.Item>
                <a href="#/prompting" className={`nav-link ${isActive('/prompting') ? 'active' : ''}`}>{t("menu3_name")}</a>
              </Nav.Item>
            </Nav>

              {/* <button className='button-primary' style={{margin:'2px'}}>FAQ</button>   */}
              {/* <button className='button-primary' style={{margin:'2px'}} onClick={() => handleLogout()}>
              Log out
            </button> */}
            <Nav className="d-flex align-items-center"> 
              {location.pathname !== '/introduction' &&
              <Form.Group controlId="modelSelect" className="d-flex align-items-center mb-0"> 
                <Form.Label className="mb-0 me-2">Model:</Form.Label> 
                <Form.Select aria-label="Select Model"  value={selectedModel} onChange={handleModelChange}>
                  {models.map((m) => (
                    <option key={m} value={m}>{m}</option>
                  ))}
                </Form.Select>
                <Form.Label className="mb-0 ms-3 me-2" htmlFor="modeSelect">Agents:</Form.Label>
                <Form.Select id="modeSelect" aria-label="Select multi-agent design" value={mode} onChange={handleModeChange}>
                  <option value="supervisor">Supervisor</option>
                  <option value="swarm">Swarm</option>
                  <option value="planner">Plan and execute</option>
                  <option value="deep">Deep agent</option>
                </Form.Select>
                <Form.Check
                  type="switch"
                  id="reviewSqlSwitch"
                  className="ms-3 mb-0 text-nowrap"
                  label="Review SQL"
                  checked={reviewSql}
                  onChange={handleReviewChange}
                />
              </Form.Group>
              }
            </Nav>
          </Navbar.Collapse>
        </Container>
      </Navbar>
    </>
  );
};

export default NavbarMenu;