# app.py
import streamlit as st
import pandas as pd
import numpy as np
import altair as alt
import json
from io import StringIO

st.set_page_config(page_title="JCT 실시간 연동 배구", layout="wide", initial_sidebar_state="expanded")

# ---------------------------
# --- CSS / Dark Theme ------
# ---------------------------
dark_css = """
<style>
:root {
  --bg: #1A1A2E;
  --card: #11121a;
  --accent: #00A3FF;
  --muted: #9aa4b2;
  --glow: 0 0 18px rgba(0,163,255,0.25);
}
html, body, .reportview-container, .main {
  background-color: var(--bg);
  color: #E6EEF6;
}
.stApp > header {visibility: hidden;}
.card {
  background: linear-gradient(180deg, rgba(255,255,255,0.02), rgba(255,255,255,0.01));
  border-radius: 12px;
  padding: 16px;
  box-shadow: 0 4px 24px rgba(0,0,0,0.6);
  border: 1px solid rgba(255,255,255,0.03);
}
.glow {
  box-shadow: var(--glow);
  border-radius: 10px;
  border: 1px solid rgba(0,163,255,0.35);
}
.small-muted { color: var(--muted); font-size: 12px; }
.header {
  font-size: 20px; font-weight:700; color: var(--accent);
}
.kv {
  font-size:14px; color:#cfeeff;
}
.button {
  background: linear-gradient(90deg, rgba(0,163,255,0.2), rgba(0,163,255,0.08));
  border: 1px solid rgba(0,163,255,0.25);
  padding:8px 12px; border-radius:8px;
}
</style>
"""
st.markdown(dark_css, unsafe_allow_html=True)

# ---------------------------
# --- Helper functions ------
# ---------------------------
def read_gsheet_csv(url):
    # Accept either a Google Sheets "share" URL or direct csv export url.
    # transform if needed to export? if user provides share link, try to extract sheet id
    try:
        if "docs.google.com" in url:
            if "/edit" in url:
                gid = url.split('/d/')[1].split('/')[0]
                export_url = f"https://docs.google.com/spreadsheets/d/{gid}/export?format=csv"
            elif "export?format=csv" in url:
                export_url = url
            else:
                export_url = url
            df = pd.read_csv(export_url)
        else:
            df = pd.read_csv(url)
        return df
    except Exception as e:
        st.error(f"Google Sheets 읽기 실패: {e}")
        return None

def normalize_series(series, higher_is_better=True):
    # scale to 0-100
    s = pd.to_numeric(series, errors='coerce')
    if s.isnull().all():
        return pd.Series([50]*len(s))
    if not higher_is_better:
        s = -s
    mn, mx = s.min(), s.max()
    if mn == mx:
        return pd.Series([50]*len(s))
    scaled = (s - mn) / (mx - mn) * 100
    return scaled

def compute_scores(df, metric_weights):
    # metric_weights: dict {col:weight}
    norm = pd.DataFrame(index=df.index)
    for col, cfg in metric_weights.items():
        if col not in df.columns:
            norm[col] = 50
        else:
            norm[col] = normalize_series(df[col], higher_is_better=cfg.get("higher_is_better", True))
    # weighted sum normalized to 100
    total_w = sum([w for w in metric_weights.values() if isinstance(w, (int,float))]) if False else None
    # metric_weights may contain dict, unify
    weights = {col: cfg["weight"] if isinstance(cfg, dict) else cfg for col, cfg in metric_weights.items()}
    wsum = sum(weights.values()) if sum(weights.values())>0 else 1
    score = sum(norm[col] * weights[col] for col in weights) / wsum
    return score, norm

def snake_draft_assign(captain_names, players_df, teams_count=4):
    # players_df must not contain captains
    # produce list of teams (dict) with players assigned in snake order by selecting highest remaining
    # We'll order players by descending composite score, then simulate snake picking from lowest-captain team first per spec.
    # But in spec: "종합 점수가 가장 낮은 주장의 팀부터 선수를 선발" -> This means captains' teams are ordered by captain score ascending.
    capt_scores = players_df.loc[captain_names, 'composite_score'] if set(captain_names).issubset(set(players_df.index)) else pd.Series({c:players_df.loc[players_df['name']==c,'composite_score'].iloc[0] if len(players_df.loc[players_df['name']==c])>0 else 50 for c in captain_names})
    # create teams
    ordered_capt = list(capt_scores.sort_values().index)
    team_players = {c: [c] for c in ordered_capt}
    pool = players_df.drop(index=ordered_capt).sort_values('composite_score', ascending=False)  # pick best first
    round_num = 0
    capt_order = ordered_capt.copy()
    while not pool.empty:
        if round_num % 2 == 0:
            pick_order = capt_order
        else:
            pick_order = capt_order[::-1]
        for cap in pick_order:
            if pool.empty:
                break
            chosen_idx = pool.index[0]
            team_players[cap].append(chosen_idx)
            pool = pool.drop(index=chosen_idx)
        round_num += 1
    return team_players

# ---------------------------
# --- UI: Sidebar inputs ----
# ---------------------------
st.sidebar.markdown("<div class='card'><div class='header'>데이터 입력 · 불러오기</div></div>", unsafe_allow_html=True)
with st.sidebar:
    gsheet_url = st.text_input("Google Sheets 공유 URL (또는 CSV URL)", placeholder="https://docs.google.com/spreadsheets/...")
    uploaded = st.file_uploader("또는 CSV 업로드", type=["csv"], accept_multiple_files=False)
    default_weights_json = json.dumps({
        "height": {"weight": 1.0, "higher_is_better": True},
        "speed_50m": {"weight": 1.0, "higher_is_better": False},
        "serve_accuracy": {"weight": 1.0, "higher_is_better": True},
        "spike_power": {"weight": 1.0, "higher_is_better": True}
    }, ensure_ascii=False, indent=2)
    st.markdown("**정규화 가중치(JSON)**")
    weights_text = st.text_area("metric_weights", value=default_weights_json, height=160)
    if st.button("데이터 불러오기"):
        df = None
        if gsheet_url.strip():
            df = read_gsheet_csv(gsheet_url.strip())
        if df is None and uploaded is not None:
            try:
                df = pd.read_csv(uploaded)
            except Exception as e:
                st.error(f"파일 읽기 실패: {e}")
        if df is None:
            st.warning("데이터를 불러오지 못했습니다. Google Sheets URL 또는 CSV를 업로드 해주세요.")
            st.session_state['players_df'] = None
        else:
            # expected columns: id, name, gender, height, speed_50m, serve_accuracy, spike_power
            df = df.rename(columns={c:c.strip() for c in df.columns})
            # make sure name column exists
            if 'name' not in df.columns and '이름' in df.columns:
                df.rename(columns={'이름':'name'}, inplace=True)
            df = df.fillna('')
            st.session_state['players_df'] = df
            st.success("데이터 로드 성공")

# ---------------------------
# --- Load from session or sample
# ---------------------------
if 'players_df' not in st.session_state or st.session_state.get('players_df') is None:
    # show sample data and allow loading it
    st.header("JCT 배구: 데이터가 없습니다. 샘플로 시작하세요.")
    sample = pd.DataFrame([
        {"id":1,"name":"김가람","gender":"M","height":170,"speed_50m":7.8,"serve_accuracy":70,"spike_power":75},
        {"id":2,"name":"이수진","gender":"F","height":165,"speed_50m":8.2,"serve_accuracy":80,"spike_power":65},
        {"id":3,"name":"박준형","gender":"M","height":178,"speed_50m":7.5,"serve_accuracy":68,"spike_power":85},
        {"id":4,"name":"최예린","gender":"F","height":160,"speed_50m":8.5,"serve_accuracy":85,"spike_power":60},
        {"id":5,"name":"정호영","gender":"M","height":175,"speed_50m":7.9,"serve_accuracy":72,"spike_power":78},
        {"id":6,"name":"한소영","gender":"F","height":168,"speed_50m":8.0,"serve_accuracy":75,"spike_power":70},
        {"id":7,"name":"오민수","gender":"M","height":180,"speed_50m":7.4,"serve_accuracy":65,"spike_power":88},
        {"id":8,"name":"유진아","gender":"F","height":162,"speed_50m":8.3,"serve_accuracy":82,"spike_power":63}
    ])
    st.session_state['players_df'] = sample
players = st.session_state['players_df'].copy()

# Normalize & compute composite
try:
    metric_weights = json.loads(weights_text)
except:
    metric_weights = {
        "height": {"weight": 1.0, "higher_is_better": True},
        "speed_50m": {"weight": 1.0, "higher_is_better": False},
        "serve_accuracy": {"weight": 1.0, "higher_is_better": True},
        "spike_power": {"weight": 1.0, "higher_is_better": True}
    }

# ensure name index
if 'name' in players.columns:
    players = players.set_index('name', drop=False)
else:
    players = players.reset_index().set_index('name', drop=False)

# prepare metric mapping: convert metric_weights to expected shape
metric_cfg = {}
for k,v in metric_weights.items():
    if isinstance(v, dict):
        metric_cfg[k] = {"weight": v.get("weight",1.0), "higher_is_better": v.get("higher_is_better", True)}
    else:
        metric_cfg[k] = {"weight": v, "higher_is_better": True}

# fill missing numeric cols with NaN
for col in metric_cfg.keys():
    if col not in players.columns:
        players[col] = np.nan

# compute scores
weights_for_compute = {k: {"weight": metric_cfg[k]["weight"], "higher_is_better": metric_cfg[k]["higher_is_better"]} for k in metric_cfg}
score_series, norm_df = compute_scores(players, weights_for_compute)
players['composite_score'] = score_series
players_norm = players.join(norm_df.add_suffix('_norm'))

# ---------------------------
# --- Main layout ----------
# ---------------------------
st.markdown("<div class='card header' style='margin-bottom:12px'>JCT 실시간 연동 배구 — Streamlit Edition</div>", unsafe_allow_html=True)
col1, col2 = st.columns([2.5,1])

with col1:
    st.markdown("<div class='card'><div class='header'>선수 목록 & 정규화 점수</div>", unsafe_allow_html=True)
    st.dataframe(players[['id','gender','height','speed_50m','serve_accuracy','spike_power','composite_score']].reset_index(drop=True))

    # radar-like comparison via altair: show normalized metrics for selected two players
    st.markdown("<div class='card' style='margin-top:12px'><div class='header'>두 선수 비교 (레이더형 대체)</div>", unsafe_allow_html=True)
    p1, p2 = st.selectbox("선수 A", options=list(players.index), index=0), st.selectbox("선수 B", options=list(players.index), index=1)
    def make_radar_data(name):
        if name not in players_norm.index:
            return pd.DataFrame()
        d = players_norm.loc[name, [c for c in players_norm.columns if c.endswith('_norm')]].reset_index()
        d.columns = ['metric','value']
        d['metric'] = d['metric'].str.replace('_norm','')
        d['player'] = name
        return d
    r1 = make_radar_data(p1)
    r2 = make_radar_data(p2)
    radar_df = pd.concat([r1,r2], ignore_index=True)
    if not radar_df.empty:
        chart = alt.Chart(radar_df).mark_line(point=True).encode(
            theta=alt.Theta('metric:N'),
            radius=alt.Radius('value:Q', scale=alt.Scale(domain=(0,100))),
            color='player:N'
        ).properties(height=300)
        st.altair_chart(chart, use_container_width=True)
    st.markdown("</div>", unsafe_allow_html=True)

    # Draft area
    st.markdown("<div class='card' style='margin-top:12px'><div class='header'>공정한 드래프트(주장 선택 → 스네이크 자동배치)</div>", unsafe_allow_html=True)
    with st.form("draft_form"):
        num_teams = st.selectbox("선팀(팀 수)", [2,3,4], index=2)
        captains = st.multiselect("주장 4명 선택 (권장 4명, 선택된 순서 무관)", options=list(players.index), default=list(players.index[:num_teams]))
        manual_mode = st.checkbox("수동 픽 허용 (드래프트 진행 중 팀 클릭으로 수동 배정)", value=False)
        submit_draft = st.form_submit_button("스네이크 드래프트 자동 배치")
    if submit_draft:
        if len(captains) < num_teams:
            st.warning("팀 수에 맞게 각 팀의 주장을 선택해주세요.")
        else:
            # ensure captains length equals num_teams; take first num_teams if more given
            captains = captains[:num_teams]
            # call assign
            # For snake logic we assume players index are names; must ensure captains in index
            # If index is not name, we used name as index earlier.
            # Prepare players_df for draft
            draft_df = players.copy()
            # ensure index unique names
            if not set(captains).issubset(set(draft_df.index)):
                st.error("주장 이름이 데이터와 일치하지 않습니다.")
            else:
                teams = snake_draft_assign(captains, draft_df, teams_count=num_teams)
                # store into session
                st.session_state['teams'] = teams
                st.success("드래프트 완료 — 팀이 자동 배정되었습니다.")

    # if teams exist, show
    if 'teams' in st.session_state:
        teams = st.session_state['teams']
        st.markdown("### 팀 구성")
        cols = st.columns(len(teams))
        for i,(cap, members) in enumerate(teams.items()):
            with cols[i]:
                st.markdown(f"**팀: {cap} (주장)**")
                for m in members:
                    # m might be name index label
                    st.write(f"- {m}")
                # show average composite
                avg_score = players.loc[members,'composite_score'].mean() if len(members)>0 else 0
                st.markdown(f"<div class='small-muted'>평균 점수: {avg_score:.1f}</div>", unsafe_allow_html=True)

    st.markdown("</div>", unsafe_allow_html=True)

with col2:
    st.markdown("<div class='card'><div class='header'>팀 밸런스 실시간 미리보기</div>", unsafe_allow_html=True)
    if 'teams' in st.session_state:
        # compute metrics per team
        summary = []
        for cap,members in st.session_state['teams'].items():
            m_df = players.loc[members]
            summary.append({
                "team": str(cap),
                "avg_score": float(m_df['composite_score'].mean()),
                "avg_height": float(m_df['height'].mean()),
                "male": int((m_df['gender']=='M').sum()),
                "female": int((m_df['gender']=='F').sum()),
                "size": len(members)
            })
        sum_df = pd.DataFrame(summary)
        st.dataframe(sum_df)
        # bar chart for avg_score
        chart = alt.Chart(sum_df).mark_bar().encode(
            x='team:N',
            y='avg_score:Q',
            tooltip=['team','avg_score','avg_height','male','female','size']
        ).properties(height=220)
        st.altair_chart(chart, use_container_width=True)
    else:
        st.info("먼저 드래프트를 실행해 주세요.")

    st.markdown("<div style='height:12px'></div>", unsafe_allow_html=True)
    st.markdown("<div class='card'><div class='header'>팀 저장 / 내보내기</div>", unsafe_allow_html=True)
    if st.button("팀 구성 JSON 내보내기"):
        if 'teams' in st.session_state:
            export = {"teams": st.session_state['teams']}
            st.download_button("다운로드(JSON)", data=json.dumps(export, ensure_ascii=False, indent=2), file_name="jct_teams.json")
        else:
            st.warning("저장할 팀이 없습니다.")
    st.markdown("</div>", unsafe_allow_html=True)

# ---------------------------
# --- Match host / client --- (Placeholder / integration hints)
# ---------------------------
st.markdown("<div class='card' style='margin-top:12px'><div class='header'>실시간 연동 (설명 및 연동 포인트)</div>", unsafe_allow_html=True)
st.markdown("""
**현재 구현된 항목**
- 로컬 데이터 정규화 및 드래프트 자동화
- 팀 요약·그래프·내보내기

**실시간 P2P / 호스트-클라이언트 연동 안내 (추가 구현 필요)**
1. Streamlit에서 PeerJS(P2P WebRTC)를 직접 쓰려면, `st.components.v1.html()`로 해당 JS 코드를 삽입해 호스트가 '참여 코드'를 발급하고, 클라이언트가 연결하도록 구성해야 합니다.
2. 권장(간단) : Firebase Realtime Database / Firestore를 '교환 매체'로 사용하면 Streamlit(파이썬) ↔ 브라우저(JS) 간 실시간 동기화가 쉬워집니다. (호스트가 DB에 상태를 쓰고, 클라이언트가 DB를 구독)
3. 보안/배포: PeerJS로 P2P 연결을 쓸 경우 NAT/방화벽 이슈가 있으므로 TURN 서버 구성이 필요할 수 있습니다.
4. 저는 원하시면 이 앱의 오른쪽 상단에 **호스트 생성 / 참여 코드** 기능을 추가하고, `st.components`로 PeerJS 클라이언트/서버 스니펫을 삽입해 실시간 동기화를 이어서 구현해드리겠습니다.

(참고) 아래는 간단한 연동 포인트 예시:
- Host: 드래프트 완료 → `st.session_state['teams']` JSON을 Firebase에 쓰기 → 발급된 room_id를 보여줌
- Client: room_id 입력 → Firebase에서 해당 노드를 리스닝(폴링 혹은 JS SDK를 통한 실시간 감지) → 업데이트 시 UI 리렌더링
""", unsafe_allow_html=True)

st.markdown("</div>", unsafe_allow_html=True)

# ---------------------------
# --- Footer / Notes -------
# ---------------------------
st.markdown("<div class='card' style='margin-top:12px'><div class='small-muted'>배포 노트: Streamlit Cloud의 환경변수에 Google API 키나 Firebase 키는 노출 주의. 민감키는 서버에서 안전하게 관리하세요.</div></div>", unsafe_allow_html=True)
