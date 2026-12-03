import {
  QueryClient,
  QueryClientProvider,
  useQuery,
} from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { getHealth } from "../api/health";
import "./styles.css";

const queryClient = new QueryClient();
const messages = {
  pending: "正在连接服务",
  success: "API 已连接",
  error: "API 连接失败",
};

function App() {
  const { status } = useQuery({
    queryKey: ["health"],
    queryFn: ({ signal }) => getHealth(signal),
    retry: false,
  });

  return (
    <main>
      <h1>回测工作台</h1>
      <p role="status">{messages[status]}</p>
    </main>
  );
}

const root = document.getElementById("root");
if (!root) {
  throw new Error("Missing application root");
}

createRoot(root).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <App />
    </QueryClientProvider>
  </StrictMode>,
);
