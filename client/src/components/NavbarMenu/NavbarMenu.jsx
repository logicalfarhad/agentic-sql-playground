import React, { useState, useEffect } from "react";
import { useLocation } from 'react-router-dom';
import { useTranslation } from "react-i18next";
import Header from "../../pages/Header";
import Container from 'react-bootstrap/Container';
import Nav from 'react-bootstrap/Nav';
import Navbar from 'react-bootstrap/Navbar';
import Form from 'react-bootstrap/Form'
import '../../style/NavbarMenu.css'

const NavbarMenu = () => {
  const { t, i18n } = useTranslation();
  const location = useLocation();
  const [selectedModel, setSelectedModel] = useState('gpt'); // Default to "GPT"
  const isActive = (path) => {
    return location.pathname === path;
  };
    // Load from localStorage on component mount
    useEffect(() => {
      const storedModel = localStorage.getItem('selectedModel');
      if (storedModel) {
        setSelectedModel(storedModel);
      }
      else{
        // Set default model to "Gpt-4o-mini" if no value exists
        const defaultModel = 'Gpt-4o-mini';
        setSelectedModel(defaultModel);
        localStorage.setItem('selectedModel', defaultModel);
      }
    }, []);
  
    // Handle the selection change and save to localStorage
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
                  <option value="Gpt-4o-mini">Gpt-4o-mini</option>
                  <option value="Gpt-3.5-turbo">Gpt-3.5-turbo</option>
                  <option value="Mistral-7B-Instruct-v0.3_t2t">Mistral-7B-Instruct-v0.3_t2t</option>
                </Form.Select>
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