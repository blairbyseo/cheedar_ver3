import { Building2, Search } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import { api } from "../api/api";

/* 기관 관리 (슈퍼 전용).
 *
 * 기관 = 병원일 수도, 담당 교수 한 명일 수도 있는 회원 묶음. 회원은 기관 초대코드로 가입하면
 * 그 기관 소속이 되고, 기관 관리자 계정은 자기 기관 회원만 본다.
 *
 * 기관 관리자 계정을 만드는 일은 여기 없다 — 비밀번호가 한 번만 표시되므로 서버 터미널에서 한다:
 *   docker exec cheddar-backend python -m app.scripts.sites add-admin <아이디> --site <기관코드>
 */
export default function SiteAdmin() {
  const [sites, setSites] = useState(null);
  const [noSite, setNoSite] = useState(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const [code, setCode] = useState("");
  const [name, setName] = useState("");
  const [isBusy, setIsBusy] = useState(false);

  const [q, setQ] = useState("");
  const [members, setMembers] = useState(null);

  const load = useCallback(() => {
    api
      .sites()
      .then(setSites)
      .catch((e) => setError(e.message));
    api
      .noSite()
      .then((s) => setNoSite({ ...s, name: "기관 없는 회원" }))
      .catch((e) => setError(e.message));
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  // 동작 하나를 실행하고 결과 문구를 띄운다
  async function run(action, done) {
    setError("");
    setNotice("");
    try {
      const result = await action();
      setNotice(done(result));
      load();
      return result;
    } catch (e) {
      setError(e.message);
      return null;
    }
  }

  async function createSite(e) {
    e.preventDefault();
    if (isBusy) return;
    setIsBusy(true);
    const made = await run(
      () => api.createSite({ code: code.trim(), name: name.trim() }),
      (s) => `${s.name} (${s.code}) 기관을 만들었어요.`
    );
    if (made) {
      setCode("");
      setName("");
    }
    setIsBusy(false);
  }

  function rename(site) {
    const next = window.prompt("기관 이름", site.name);
    if (!next || next.trim() === site.name) return;
    run(() => api.renameSite(site.code, next.trim()), (s) => `이름을 '${s.name}'(으)로 바꿨어요.`);
  }

  // group: 기관 또는 '기관 없는 회원'(code 없음)
  function editAlertEmails(group) {
    const next = window.prompt(
      `${group.name} 위험 신호 알림을 받을 메일 (여러 명이면 쉼표로)\n비우면 메일이 가지 않고 '위험 신호' 화면에만 남습니다.`,
      (group.alert_emails || []).join(", ")
    );
    if (next === null) return;
    const emails = next.split(",");
    run(
      () => (group.code ? api.setSiteAlertEmails(group.code, emails) : api.setNoSiteAlertEmails(emails)),
      (s) => (s.alert_emails.length ? `${group.name} 알림을 ${s.alert_emails.join(", ")}(으)로 보내요.` : `${group.name} 알림 메일을 껐어요. 위험 신호 화면에만 남아요.`)
    );
  }

  function issueCode(site) {
    const wanted = window.prompt(
      `${site.name} 가입용 초대코드 (비우면 자동 생성)\n이 코드로 가입한 회원은 ${site.name} 소속이 됩니다.`,
      ""
    );
    if (wanted === null) return;
    run(
      () => api.createInviteCode({ code: wanted.trim(), label: `${site.name} 가입용`, siteCode: site.code }),
      (c) => `${site.name} 초대코드 ${c.code} 를 발급했어요. 차단·인원 제한은 '초대코드' 메뉴에서 해요.`
    );
  }

  async function search(e) {
    e?.preventDefault();
    setError("");
    try {
      const res = await api.findMembers(q.trim(), (sites || []).map((s) => s.code));
      setMembers(res.items);
    } catch (err) {
      setError(err.message);
    }
  }

  async function move(member, siteCode) {
    const target = sites.find((s) => s.code === siteCode)?.name || "기관 없음";
    if (!window.confirm(`${member.user_id} 회원을 '${target}'(으)로 옮길까요?\n옮기면 볼 수 있는 관리자 계정이 바뀝니다.`)) return;
    const moved = await run(
      () => api.setMemberSite(member.id, siteCode),
      () => `${member.user_id} → ${target}`
    );
    if (moved) search();
  }

  return (
    <div className="page">
      <header className="page-header">
        <h1>기관 관리</h1>
        <p className="page-desc">
          기관 관리자 계정은 자기 기관 회원만 봅니다. 운영팀 화면에서는 기관 회원이 기본으로 숨겨지고,
          위쪽의 “○○ 포함”을 체크하면 함께 보여요.
        </p>
      </header>

      {error && <p className="error-banner">{error}</p>}
      {notice && <p className="muted">{notice}</p>}

      <form className="invite-form" onSubmit={createSite}>
        <div className="invite-form-row">
          <label>
            기관 코드
            <input value={code} onChange={(e) => setCode(e.target.value)} placeholder="예: ssg (영문 소문자·숫자)" required />
          </label>
          <label>
            기관 이름
            <input value={name} onChange={(e) => setName(e.target.value)} placeholder="예: 신세계병원" required />
          </label>
          <button className="btn-primary" type="submit" disabled={isBusy}>
            {isBusy ? "만드는 중…" : "기관 만들기"}
          </button>
        </div>
      </form>

      {noSite && (
        <div className="safety-list" style={{ marginBottom: 14 }}>
          <div className="safety-card" style={{ borderLeftColor: "#9ca3af" }}>
            <div className="safety-main">
              <p className="safety-user">{noSite.name}</p>
              <p className="safety-meta">회원 {noSite.member_count}명</p>
              <p className="safety-meta">알림 메일: {noSite.alert_emails.join(", ") || "아직 없음 (메일이 가지 않아요)"}</p>
            </div>
            <div className="safety-actions">
              <button className="btn-ghost" onClick={() => editAlertEmails(noSite)}>알림 메일</button>
            </div>
          </div>
        </div>
      )}

      {!sites ? (
        <p className="muted">불러오는 중…</p>
      ) : sites.length === 0 ? (
        <p className="muted">아직 기관이 없어요. 기관이 없으면 모든 회원이 지금처럼 운영팀 화면에 보입니다.</p>
      ) : (
        <div className="safety-list">
          {sites.map((s) => (
            <div key={s.code} className="safety-card" style={{ borderLeftColor: "#5b7fd1" }}>
              <div className="safety-main">
                <div className="safety-top">
                  <span className="risk-badge" style={{ color: "#33508f", background: "#e8eefb" }}>
                    <Building2 size={13} /> {s.code}
                  </span>
                </div>
                <p className="safety-user">{s.name}</p>
                <p className="safety-meta">회원 {s.member_count}명</p>
                <p className="safety-meta">관리자 계정: {s.admin_accounts.join(", ") || "아직 없음 (서버 터미널에서 만들어요)"}</p>
                <p className="safety-meta">초대코드: {s.invite_codes.join(", ") || "아직 없음"}</p>
                <p className="safety-meta">알림 메일: {(s.alert_emails || []).join(", ") || "아직 없음 (메일이 가지 않아요)"}</p>
              </div>
              <div className="safety-actions">
                <button className="btn-ghost" onClick={() => rename(s)}>이름 바꾸기</button>
                <button className="btn-ghost" onClick={() => editAlertEmails(s)}>알림 메일</button>
                <button className="btn-primary" onClick={() => issueCode(s)}>초대코드 발급</button>
              </div>
            </div>
          ))}
        </div>
      )}

      {sites && sites.length > 0 && (
        <section className="site-members">
          <h2>회원 기관 옮기기</h2>
          <p className="page-desc">이미 가입한 회원을 기관에 붙이거나 뗍니다. 새 회원은 기관 초대코드로 가입하면 자동으로 붙어요.</p>
          <form className="site-member-search" onSubmit={search}>
            <Search size={16} />
            <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="아이디·닉네임·이메일" />
            <button className="btn-ghost" type="submit">찾기</button>
          </form>
          {members && members.length === 0 && <p className="muted">찾는 회원이 없어요.</p>}
          {members && members.length > 0 && (
            <table className="data-table">
              <thead>
                <tr>
                  <th>ID</th>
                  <th>아이디</th>
                  <th>닉네임</th>
                  <th>기관</th>
                </tr>
              </thead>
              <tbody>
                {members.map((m) => (
                  <tr key={m.id}>
                    <td>{m.id}</td>
                    <td>{m.user_id}</td>
                    <td>{m.nickname || "—"}</td>
                    <td>
                      <select value={m.site_code || ""} onChange={(e) => move(m, e.target.value || null)}>
                        <option value="">기관 없음</option>
                        {sites.map((s) => (
                          <option key={s.code} value={s.code}>{s.name}</option>
                        ))}
                      </select>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>
      )}
    </div>
  );
}
