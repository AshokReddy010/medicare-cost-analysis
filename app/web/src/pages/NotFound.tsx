import { Link } from "react-router-dom";

export default function NotFound() {
  return (
    <div className="empty">
      <h1 className="page-title">This page is not in the file</h1>
      <p><Link to="/">Back to the desk</Link></p>
    </div>
  );
}
