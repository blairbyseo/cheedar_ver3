import { useEffect, useState } from "react";

import { api } from "../api/api";

/* 현금 보상 내용을 이용자 화면에 보일지 정하는 스위치 (슈퍼 전용 — 서버도 같은 규칙으로 막는다).
 * 상태를 읽지 못하면 켜고 끌 수 없게 두고, 그동안 이용자 화면은 서버가 꺼진 것으로 처리한다. */
export default function RewardVisibilitySwitch() {
  const [data, setData] = useState(null); // { enabled, history }
  const [error, setError] = useState("");
  const [isBusy, setIsBusy] = useState(false);

  useEffect(() => {
    api
      .rewardVisibility()
      .then(setData)
      .catch((e) => setError(`스위치 상태를 읽지 못했어요. ${e.message}`));
  }, []);

  async function toggle() {
    const next = !data.enabled;
    const question = next
      ? "이용자 화면에 현금 보상 내용을 보이고 새 신청을 받을까요?\n모든 기관의 이용자에게 함께 보입니다."
      : "이용자 화면에서 현금 보상 내용을 숨기고 새 신청을 막을까요?\n이미 받은 신청은 그대로 남습니다.";
    if (!window.confirm(question)) return;
    setIsBusy(true);
    setError("");
    try {
      setData(await api.setRewardVisibility(next));
    } catch (e) {
      setError(`바꾸지 못했어요. ${e.message}`);
    } finally {
      setIsBusy(false);
    }
  }

  const enabled = data?.enabled === true;

  return (
    <section className="reward-visibility">
      <div className="reward-visibility-row">
        <div>
          <h2 id="reward-visibility-title">이용자 화면에 현금 보상 보이기</h2>
          <p className="muted">
            끄면 홈 자막, 포인트 탭 카드, 보상 규정이 사라지고 새 신청을 받지 않아요. 이미 받은
            신청은 아래에서 계속 처리할 수 있어요.
          </p>
        </div>
        <button
          type="button"
          role="switch"
          aria-checked={enabled}
          aria-labelledby="reward-visibility-title"
          className="reward-visibility-switch"
          disabled={!data || isBusy}
          onClick={toggle}
        >
          <span className="reward-visibility-knob" aria-hidden="true" />
          <span>{!data ? "확인 안 됨" : enabled ? "켜짐" : "꺼짐"}</span>
        </button>
      </div>
      {error && <p className="error-banner">{error}</p>}
      {data &&
        (data.history.length === 0 ? (
          <p className="muted">아직 바꾼 적이 없어요. 기본값은 꺼짐이에요.</p>
        ) : (
          <details>
            <summary>변경 이력</summary>
            <ul>
              {data.history.map((h) => (
                <li key={h.changed_at}>
                  {new Date(h.changed_at).toLocaleString("ko-KR")} · {h.changed_by_login} ·{" "}
                  {h.enabled ? "켬" : "끔"}
                </li>
              ))}
            </ul>
          </details>
        ))}
    </section>
  );
}
