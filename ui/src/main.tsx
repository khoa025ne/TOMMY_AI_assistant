import { createRoot } from "react-dom/client";

const root = document.getElementById("root");
if (!root) throw new Error("Missing Studio mount element");

createRoot(root).render(
  <main>
    <h1>Tommy Studio</h1>
    <p>Bản nền cục bộ. Các chức năng trợ lý đang chờ tích hợp.</p>
  </main>,
);
