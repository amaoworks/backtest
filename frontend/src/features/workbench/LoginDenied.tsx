import { useSearchParams } from "react-router";

export function LoginDenied() {
  const [params] = useSearchParams();
  const sub = params.get("sub") ?? "（未知）";
  const username = params.get("username") ?? "（未知）";

  return (
    <main className="page denied-page">
      <section className="panel">
        <h1>无权访问回测工作台</h1>
        <p className="muted">
          你的账号已通过 YPASS
          认证，但尚未加入本工作台准入名单。请将以下信息发给管理员：
        </p>
        <dl className="detail">
          <dt>sub</dt>
          <dd className="num">{sub}</dd>
          <dt>用户名</dt>
          <dd>{username}</dd>
        </dl>
        <div className="toolbar">
          <a className="btn-link" href="/">
            返回首页
          </a>
        </div>
      </section>
    </main>
  );
}
