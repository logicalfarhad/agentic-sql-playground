// Single place for the backend base URL (FastAPI on :4000 in dev, nginx /api in prod).
export const API_BASE =
  process.env.NODE_ENV === "development" ? "http://localhost:4000" : "/api";
