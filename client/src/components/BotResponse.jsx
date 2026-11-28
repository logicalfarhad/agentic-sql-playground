import React, { useRef, useState, useEffect } from 'react';
import html2canvas from 'html2canvas';


import Button from 'react-bootstrap/Button';
import Modal from 'react-bootstrap/Modal';
import { Row, Col } from 'react-bootstrap';

import Chart from "./Chart"
import { API_BASE } from '../config';
import PdfDocument from "./PdfDocument" 
import ResultTable from './ResultTable';
import FullscreenIcon from '@mui/icons-material/Fullscreen';
import FullscreenExitIcon from '@mui/icons-material/FullscreenExit';
import PictureAsPdfIcon from '@mui/icons-material/PictureAsPdf';
import IconButton from '@mui/material/IconButton';
import Tooltip from '@mui/material/Tooltip';



const BotResponse = ({ response, queryResponse, question, chatLogRef, llmModel, sql, trace, threadId, checkpointId, userId, examples, route, chart, mode }) => {
  const [feedback, setFeedback] = useState(null); // null | 'saving' | 'saved' | 'error'

  // Thumbs-up stores this question->SQL pair as a few-shot example the agent can reuse.
  const sendFeedback = async () => {
    setFeedback('saving');
    try {
      const r = await fetch(`${API_BASE}/feedback`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          thread_id: threadId,
          checkpoint_id: checkpointId, // rate exactly this answer, not the thread's latest
          mode: mode || 'supervisor',
          user_id: userId,
          model: localStorage.getItem('selectedModel') || undefined,
        }),
      });
      setFeedback(r.ok ? 'saved' : 'error');
    } catch (e) {
      setFeedback('error');
    }
  };

  const [botResoponse, setBotResponse] = useState("");
  const [isPrinting, setIsPrinting] = useState(true);
  const [isButtonVisible, setIsButtonVisible] = useState(false);

  const [chartImages, setChartImages] = useState([]);
  const chartsContainerRef = useRef(null);


  const [show, setShow] = useState(false);


  const handleClose = () => setShow(false);
  const handleShow = () => setShow(true);

  const [showVisualization, setShowVisualization] = useState(false);
  const handleCloseVisualization = () => setShowVisualization(false);
  const handleShowVisualization = () => setShowVisualization(true);
  const [isFullScreen, setIsFullScreen] = useState(false);

  const toggleFullScreen = () => {
    setIsFullScreen(!isFullScreen);
  };
  const divStyle = {
    width: isFullScreen && '100%', // adjust the width as needed
    height: isFullScreen && '100%', // adjust the height as needed
    position: isFullScreen && 'fixed',
    zIndex: isFullScreen && '9999',
    paddingTop: '7px',
    left: isFullScreen&& '0',
    top: isFullScreen && '0',
    backgroundColor: "rgb(255, 255, 255)",
    transition: 'all 0.5s ease', // optional: add a transition for a smooth effect
  };

  useEffect(() => {
    let index = 1;
    let msg = setInterval(() => {
      if (response !== " - The Ultimate AI Assistant") {
        setIsButtonVisible(true);
      }
      if (!isPrinting) {
        // if isPrinting is false, clear interval and return
        clearInterval(msg);
        return;
      }
      setBotResponse(response.slice(0, index));
      if (index >= response.length) {
        clearInterval(msg);
        setIsButtonVisible(false);
      }
      index++;

      // scroll to the bottom of the page whenever the messages array is updated
      if (chatLogRef !== undefined) {
        chatLogRef.current.scrollIntoView({
          behavior: "smooth",
          block: "end",
        });
      }
    }, 10);
    return () => clearInterval(msg); // clear interval on component unmount
  }, [chatLogRef, response, isPrinting]);


  const generateImages = async () => {
    setChartImages([]);
    if (chartsContainerRef.current) {
      const chartDivs = chartsContainerRef.current.querySelectorAll('.charts-container > div');
      
      const promises = Array.from(chartDivs).map(async (div, index) => {
        const titleElement = div.querySelector('h3');
        const descriptionElement = div.querySelector('p');
        const canvasElement = div.querySelector('canvas') || div.querySelector('div');


        const chartData = {
          id: index,
          dataUrl: null,
          title: titleElement ? titleElement.textContent : '',
          description: descriptionElement ? descriptionElement.textContent : '',
        };

        /*Commenting this out for now because route is not there and it still using openAI
        Implement route in llama2 and then use it*/
        
        // let field = descriptionElement ? descriptionElement.textContent : '';
        // if(field !== ''){
        //   let prompt = `Based on this sql query response and data ${JSON.stringify(queryResponse)}, Generate one line description for field ${field}`
        //   // console.log(prompt);
        //   try {
        //     const response = await fetch(`http://localhost:4000/openai?prompt=${prompt}`, {
        //       method: "GET",
        //       headers: { "Content-Type": "application/json" },
        //     });
        //     const data = await response.json();
        //     // console.log(data.result);
        //     chartData['description'] = data.result;
        //   } catch (err) {
        //     console.log(err);
        //   }
        // }

        
        const canvas = await html2canvas(canvasElement);
        const imageDataUrl = canvas.toDataURL('image/png');
        chartData.dataUrl = imageDataUrl;
        return chartData;
      });
  
      const chartDataArray = await Promise.all(promises);
      setChartImages(chartDataArray); 
    }
  };



  const stopPrinting = () => setIsPrinting(!isPrinting);

  return (
    <>
      <pre className='text-font' style={{fontSize:'16px'}}>
        {botResoponse.trim()}
        {botResoponse === response ? "" : "|"}
      </pre>
      

      <br />
      {!isButtonVisible && (sql || (trace && trace.length > 0) || (route && route.length > 0)) && (
        <details className="agent-details">
          <summary>
            How I got this ({route && route.length ? `${route.length} specialist${route.length > 1 ? 's' : ''}, ` : ''}
            {trace ? trace.length : 0} tool calls)
          </summary>
          {trace && trace.length > 0 && (
            <ol className="agent-trace">
              {trace.map((step, i) => (
                <li key={i} className={step.ok ? '' : 'agent-trace-error'}>
                  <code>{step.tool}</code>{' '}
                  {step.tool === 'run_sql' ? '' : <span>{JSON.stringify(step.args)}</span>}
                  {!step.ok && <span> (error, retried)</span>}
                </li>
              ))}
            </ol>
          )}
          {route && route.length > 0 && (
            <div className="agent-examples">
              {mode === 'swarm' ? 'Swarm handoffs' : 'Supervisor routed to'}: <code>{route.join(' → ')}</code>
            </div>
          )}
          {examples && examples.length > 0 && (
            <div className="agent-examples">
              Similar examples recalled from memory:
              <ul>{examples.map((q, i) => <li key={i}>{q}</li>)}</ul>
            </div>
          )}
          {sql && <pre className="agent-sql">{sql}</pre>}
        </details>
      )}
      {!isButtonVisible && sql && threadId && (
        <div className="agent-feedback">
          {feedback === 'saved' ? (
            <span>Saved. I will use this query as an example for similar questions.</span>
          ) : (
            <button type="button" onClick={sendFeedback} disabled={feedback === 'saving'}>
              👍 Correct, learn from this
            </button>
          )}
          {feedback === 'error' && <span className="agent-trace-error"> Could not save feedback.</span>}
        </div>
      )}
      <div style={{fontWeight:'bold', textAlign:'right', fontSize:'18px'}}>
      <p>{llmModel}</p>
      </div>

      {queryResponse !== undefined && queryResponse.length && (
        <>
          {/* <Button variant="primary" onClick={handleShow}>
        Show Query Response
      </Button> */}

          {/* {!isButtonVisible && (
            <button className="query-response" onClick={handleShow}>
              Show Query Response
            </button>
          )} */}
          {/* <button className="query-response" onClick={handleShow}>
            Show Query Response
          </button>
          <button
            className="visualization query-response"
            onClick={handleShowVisualization}
          >
            Show Visualization
          </button> */}

          {/* {!isButtonVisible && (
            <button
              className="visualization query-response"
              onClick={handleShowVisualization}
            >
              Show Visualization/Report
            </button>
          )} */}

          {!isButtonVisible && (
            <>
              <Row className='response-result'>
                <Col 
                className='col-custom'
                  md={7}
                  xs={12}
                >

                  <ResultTable queryResponse={queryResponse}/>
                  {/* <pre className="pre-custom">
                    {JSON.stringify(queryResponse, undefined, 2)}
                  </pre> */}
                </Col>
                <Col
                  className='col-custom'
                  md={5}
                  xs={12}
                >

                  <div
                    className="charts-container"
                    ref={chartsContainerRef}
                    style={divStyle}
                  >
                    <Tooltip title="Toggle full screen">
                    <IconButton  onClick={toggleFullScreen} style={{ marginLeft: 'auto' }}>
                      {isFullScreen ? <FullscreenExitIcon /> : <FullscreenIcon />}
                    </IconButton>
                    </Tooltip>
                    {!isButtonVisible && (
                      <Tooltip title="Generate Pdf">
                    <IconButton  onClick={handleShowVisualization} style={{ marginLeft: '5px' }}>
                      <PictureAsPdfIcon />
                    </IconButton>
                    </Tooltip>
                    )}
                    <Chart data={queryResponse} spec={chart} />
                  </div>
                </Col>
              </Row>
            </>
          )}

          <Modal show={show} onHide={handleClose}>
            <Modal.Header closeButton>
              <Modal.Title>Query Response</Modal.Title>
            </Modal.Header>
            <Modal.Body>
              <pre>{JSON.stringify(queryResponse, undefined, 2)}</pre>
            </Modal.Body>
            <Modal.Footer>
              <Button variant="secondary" onClick={handleClose}>
                Close
              </Button>
            </Modal.Footer>
          </Modal>

          <Modal show={showVisualization} onHide={handleCloseVisualization}>
            <Modal.Header closeButton>
              <Modal.Title>Report</Modal.Title>
            </Modal.Header>
            <Modal.Body>
              <PdfDocument
                aiResponse={botResoponse}
                queryResp={queryResponse}
                chartsImg={chartImages}
                question={question}
              />

              <button className='button-primary' onClick={generateImages}>
                Generate Pdf with visualizations
              </button>

              {/* <PDFDownloadLink document={<PdfDocument aiResponse={botResoponse} queryResp={queryResponse} question={question} chartsImg={chartImages} />} fileName="somename.pdf">
      {({ blob, url, loading, error }) =>
        loading ? 'Loading document...' : 'Download now!'
      }
    </PDFDownloadLink> */}

              <br />
              <br />
              <br />
              <br />
              {/* <div className="charts" ref={chartsContainerRef}>
                <Chart data={queryResponse} spec={chart} />
              </div> */}
            </Modal.Body>
            <Modal.Footer>
              <Button variant="secondary" onClick={handleCloseVisualization}>
                Close
              </Button>
            </Modal.Footer>
          </Modal>
        </>
      )}
    </>
  );
};

export default BotResponse;
