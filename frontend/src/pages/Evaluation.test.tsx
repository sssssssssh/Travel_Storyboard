// @vitest-environment jsdom
/**
 * TSB-371 front-end behaviour that a human depends on.
 *
 * The assertions here are about what the page must NOT do: claim an accuracy
 * before anyone rated, reveal which side is the model, or present a missing clip
 * as an empty player.
 */
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import FootageRating from './FootageRating'
import FootageReview from './FootageReview'
import StorylineAB from './StorylineAB'
import EvaluationReport from './EvaluationReport'
import { api } from '../lib/api'

vi.mock('../lib/api', () => ({
  api: vi.fn(),
  endpoints: {
    directorCandidates: (id: string) => `/api/projects/${id}/director/candidates`,
    directorPlanPreview: (id: string) => `/api/projects/${id}/director/plans/preview`,
    directorPlanInputStatus: (id: string) => `/api/projects/${id}/director/plans/input-status`,
    evaluationSamples: (id: string) => `/api/projects/${id}/evaluation/eligible-samples`,
    evaluationClips: (id: string) => `/api/projects/${id}/evaluation/clips`,
    evaluationSessions: (id: string) => `/api/projects/${id}/evaluation/sessions`,
    evaluationAbSessions: (id: string) => `/api/projects/${id}/evaluation/ab-sessions`,
    evaluationReport: (id: string, s: string) => `/api/projects/${id}/evaluation/reports/${s}`,
    frameImage: (f: string) => `/api/frames/${f}/image`,
  },
  withToken: (path: string) => `${path}?token=TEST-TOKEN`,
  frameUrl: (frameId: string | null | undefined) =>
    frameId ? `/api/frames/${frameId}/image?token=TEST-TOKEN` : '',
}))

afterEach(() => { cleanup(); vi.clearAllMocks() })

//: The four v1 dimensions, matching the fallback the component uses when the
//: server does not send a ``rating`` block.
const LEGACY_DIMS = ['coherence', 'pacing', 'reason_credibility', 'operability']

/**
 * Score every required dimension on both sides.
 *
 * REVIEW-02 made all dimensions mandatory server-side (including the zero-weight
 * one), and the submit button now refuses an incomplete sheet. Tests that are
 * about reveal/immutability rather than scoring use this so they exercise the
 * behaviour they name instead of failing on a deliberately incomplete sheet.
 */
function scoreAll(dims: readonly string[] = LEGACY_DIMS, value = 2) {
  for (const dim of dims) {
    for (const side of ['A', 'B'] as const) {
      const button = screen.queryByTestId(`score-${side}-${dim}-${value}`)
      if (button) fireEvent.click(button)
    }
  }
}


function wrap(path: string, el: React.ReactNode) {  const qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
  render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/project/:id/evaluation/rating" element={el} />
          <Route path="/project/:id/evaluation/ab" element={el} />
          <Route path="/project/:id/evaluation/report" element={el} />
          <Route path="/project/:id/evaluation/footage" element={el} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

const ITEM = {
  item_id: 'i1', segment_id: 'seg-aaaa', asset_id: 'asset-1', channel: 'static',
  result_id: 'res-1111', evidence_state: 'freshness_unverified',
  frame_ids: ['frame-1'],
  readings: { subjects: ['lake with boats', 'wooden pier'], visible_actions: ['boats floating'] },
  source_window: { start_abs_sec: 1, end_abs_sec: 6 },
  source_available: true, review_status: 'PENDING' as const, version: 0,
  ratings: { scene: null, subject: null, action: null, timing: null,
             hallucination: null, usability: null, timing_error_sec: null },
}

const SESSION = {
  session_id: 's1', project_id: 'p1', status: 'IN_PROGRESS',
  sample_seed: 'default', sampling_rule_version: '1.0', created_at: null,
  sample_count: 1, rated_count: 0, items: [ITEM], context: {},
}

const SUMMARY_NONE = {
  evaluated_claims: 0, strict_accuracy: null, partial_or_better_rate: null,
  status: 'MANUAL_REVIEW_PENDING',
  hallucination: { severe: 0, mild: 0, judged: 0, rate: null },
}

// ---------------------------------------------------------------------------
// Rating page
// ---------------------------------------------------------------------------

test('the rating page shows N/A before any human rating', async () => {
  vi.mocked(api).mockImplementation(async (path: string) => {
    if (path.includes('/summary')) return SUMMARY_NONE
    if (path.includes('/evaluation/sessions')) return SESSION
    return {}
  })
  wrap('/project/p1/evaluation/rating?session=s1', <FootageRating />)
  const s = await screen.findByTestId('live-summary')
  expect(s.textContent).toContain('N/A')
  expect(s.textContent).not.toContain('100.0%')
})

test('each claim can be judged separately, and "unsure" is not "wrong"', async () => {
  vi.mocked(api).mockImplementation(async (path: string) => {
    if (path.includes('/summary')) return SUMMARY_NONE
    return SESSION
  })
  wrap('/project/p1/evaluation/rating?session=s1', <FootageRating />)
  await screen.findByTestId('claim-subjects:0')
  expect(screen.getByTestId('claim-subjects:0-right')).toBeTruthy()
  expect(screen.getByTestId('claim-subjects:0-wrong')).toBeTruthy()
  expect(screen.getByTestId('claim-subjects:0-unsure')).toBeTruthy()
})

test('judging one claim sends its verdict and a derived dimension score', async () => {
  const calls: { path: string; body: Record<string, unknown> }[] = []
  vi.mocked(api).mockImplementation(async (_path: string, init?: RequestInit) => {
    if (_path.includes('/summary')) return SUMMARY_NONE
    if (init?.method === 'PATCH') {
      calls.push({ path: _path, body: JSON.parse(String(init.body)) })
    }
    return SESSION
  })
  wrap('/project/p1/evaluation/rating?session=s1', <FootageRating />)
  await screen.findByTestId('claim-subjects:0-wrong')
  fireEvent.click(screen.getByTestId('claim-subjects:0-wrong'))
  await waitFor(() => expect(calls).toHaveLength(1))
  // The per-sentence verdict is what the reviewer expressed...
  expect(calls[0].body.claim_verdicts).toEqual([
    { key: 'subjects:0', verdict: 'wrong' },
  ])
  // ...and the dimension score is derived from it (all judged wrong -> 0).
  expect(calls[0].body.subject).toBe(0)
})

test('the page states it does not modify annotations or the storyboard', async () => {
  vi.mocked(api).mockImplementation(async (path: string) => {
    if (path.includes('/summary')) return SUMMARY_NONE
    if (path.includes('/evaluation/sessions')) return SESSION
    return {}
  })
  wrap('/project/p1/evaluation/rating?session=s1', <FootageRating />)
  await screen.findByTestId('claim-subjects:0')
  const body = document.body.textContent ?? ''
  expect(body).toContain('不改动标注')
})



// ---------------------------------------------------------------------------
// A/B page
// ---------------------------------------------------------------------------

const SIDE_A = {
  side: 'A', sections: [], shots: [], total_duration_sec: 10,
  target_duration_sec: 10, duration_gap_sec: 0, storyline: {},
}
const SIDE_B = { ...SIDE_A, side: 'B' }

test('the blind view shows no provenance before submitting', async () => {
  vi.mocked(api).mockImplementation(async () => ({
    session_id: 'ab1', project_id: 'p1', status: 'IN_PROGRESS', schema: '1.0',
    A: SIDE_A, B: SIDE_B, target_duration_sec: 10, revealed: false,
  }))
  wrap('/project/p1/evaluation/ab?session=ab1', <StorylineAB />)
  await screen.findByTestId('side-A')
  const body = document.body.textContent ?? ''
  expect(body).not.toContain('真实模型')
  expect(body).not.toContain('offline_rules')
})

test('a blocked A/B says so explicitly', async () => {
  vi.mocked(api).mockImplementation(async () => {
    throw Object.assign(new Error('blocked'), {
      status: 422, detail: { code: 'AB_BLOCKED_NO_REAL_MODEL_PLAN' },
    })
  })
  wrap('/project/p1/evaluation/ab?session=ab1', <StorylineAB />)
  const box = await screen.findByTestId('ab-blocked')
  expect(box.textContent).toContain('AB_BLOCKED_NO_REAL_MODEL_PLAN')
})

test('submitting reveals the mapping and states it is one reviewer', async () => {
  vi.mocked(api).mockImplementation(async (_path: string, init?: RequestInit) => {
    if (init?.method === 'POST') {
      return {
        session_id: 'ab1', project_id: 'p1', status: 'SUBMITTED', revealed: true,
        mapping: { A: 'model', B: 'offline_rules' },
        submission: { preference: 'A', scores: {}, note: '' },
        winner_mode: 'model', reviewers: 1,
        interpretation: '仅有 1 位评价者：以下只代表该评价者的偏好，不是人群胜率。',
        A: SIDE_A, B: SIDE_B,
      }
    }
    return {
      session_id: 'ab1', project_id: 'p1', status: 'IN_PROGRESS', schema: '1.0',
      A: SIDE_A, B: SIDE_B, target_duration_sec: 10, revealed: false,
    }
  })
  wrap('/project/p1/evaluation/ab?session=ab1', <StorylineAB />)
  await screen.findByTestId('side-A')
  scoreAll()
  fireEvent.click(screen.getByTestId('pref-A'))
  fireEvent.click(screen.getByTestId('submit-ab'))
  await waitFor(() => expect(screen.getByTestId('reveal-panel')).toBeTruthy())
  expect(screen.getByTestId('single-reviewer-note').textContent).toContain('不是人群胜率')
})

test('an incomplete score sheet blocks the submit and names what is missing', async () => {
  // REVIEW-02: the server rejects an incomplete sheet with 422. The button must
  // not promise a submission that will be refused, and the reviewer must be told
  // which dimensions are missing rather than guessing.
  const shot = {
    order: 1, segment_id: 'seg-a', source_in_sec: 0, source_out_sec: 4,
    planned_duration_sec: 4, timeline_start_sec: 0, narrative_role: 'development',
    selection_reason: 'r', claims: [], needs_review: [], transition_hint: '',
    pacing_hint: '',
  }
  const side = {
    side: 'A' as const, sections: [], shots: [shot], total_duration_sec: 4,
    target_duration_sec: 4, duration_gap_sec: 0, storyline: {},
  }
  const rating = {
    dimension_set: '2.0',
    scale: '0..4',
    dimensions: [
      { dimension: 'content_recognition', label: '内容识别', weight: 0.2, required: true },
      { dimension: 'film_structure', label: '成片结构', weight: 0, required: true },
    ],
  }
  let posted = false
  vi.mocked(api).mockImplementation(async (_path: string, init?: RequestInit) => {
    if (init?.method === 'POST') posted = true
    return {
      session_id: 'ab1', project_id: 'p1', status: 'IN_PROGRESS', schema: '1.1',
      A: side, B: { ...side, side: 'B' as const }, target_duration_sec: 4,
      rating, revealed: false,
    }
  })
  wrap('/project/p1/evaluation/ab?session=ab1', <StorylineAB />)
  await screen.findByTestId('side-A')

  fireEvent.click(screen.getByTestId('pref-A'))

  // Only one of the two required dimensions is scored on each side.
  fireEvent.click(screen.getByTestId('score-A-content_recognition-2'))
  fireEvent.click(screen.getByTestId('score-B-content_recognition-2'))

  const button = screen.getByTestId('submit-ab') as HTMLButtonElement
  expect(button.disabled).toBe(true)
  const notice = screen.getByTestId('ab-missing-dims')
  expect(notice.textContent).toContain('成片结构')

  fireEvent.click(button)
  expect(posted).toBe(false)

  // Completing both dimensions unblocks it.
  fireEvent.click(screen.getByTestId('score-A-film_structure-2'))
  fireEvent.click(screen.getByTestId('score-B-film_structure-2'))
  expect((screen.getByTestId('submit-ab') as HTMLButtonElement).disabled).toBe(false)
})


// ---------------------------------------------------------------------------
// Report page
// ---------------------------------------------------------------------------

const REPORT = {
  session_id: 's1', project_code: 'p1abcd',
  metric_basis: 'sentences' as const,
  scope: { n: 0, unit: '句', note: '小样本；不能代表全库准确率。' },
  sentences: { right: 0, wrong: 0, unsure: 0, judged: 0 },
  human_metrics: {
    evaluated_claims: 0, strict_accuracy: null, partial_or_better_rate: null,
    by_dimension: { scene: { evaluated: 0, strict_accuracy: null, partial_or_better_rate: null } },
    hallucination: { severe: 0, mild: 0, judged: 0, rate: null },
    counts: {},
  },
  status: 'MANUAL_REVIEW_PENDING',
  gates: { G4_MODEL_PLAN: { status: 'BLOCKED', reason: '无新额度' } },
  ab: { status: 'AB_BLOCKED_NO_REAL_MODEL_PLAN', reason: '无真实模型方案' },
  limitations: ['小样本不代表全库'],
  disclaimer: 'N/A 表示尚无有效人工判断。',
}

test('the report prints N/A and never 100% without ratings', async () => {
  vi.mocked(api).mockImplementation(async () => REPORT)
  wrap('/project/p1/evaluation/report?session=s1', <EvaluationReport />)
  await screen.findByTestId('m-strict')
  expect(screen.getByTestId('m-strict').textContent).toBe('N/A')
  expect(document.body.textContent).not.toContain('100.0%')
  expect(screen.getByTestId('pending-note')).toBeTruthy()
})

test('the report exposes the blocked gates', async () => {
  vi.mocked(api).mockImplementation(async () => REPORT)
  wrap('/project/p1/evaluation/report?session=s1', <EvaluationReport />)
  await screen.findByTestId('gate-list')
  expect(screen.getByTestId('gate-list').textContent).toContain('G4_MODEL_PLAN')
  expect(screen.getByTestId('ab-status').textContent).toContain('AB_BLOCKED')
})


// ---------------------------------------------------------------------------
// TSB-371 regression: a black player because the token never reached <video>
// ---------------------------------------------------------------------------

test('the clip video src carries the access token', async () => {
  // The real bug: the page hand-rolled sessionStorage.getItem('tsb_token'), but the
  // token lives under 'tsb.accessToken', so the src had an empty token and the
  // browser got 401 -> black frame. Asserting the element exists was not enough.
  vi.mocked(api).mockImplementation(async (path: string) => {
    if (path.includes('/clips')) {
      return {
        clip_id: 'c1', project_id: 'p1', segment_id: 'seg-1', asset_id: 'a1',
        status: 'ready', source_window: { start_abs_sec: 0, end_abs_sec: 4 },
        clip_start_abs_sec: 0, duration_sec: 4, audio_included: false,
        audio_note: '静音', max_clip_seconds: 15, source_signature_changed: false,
        segment_window_changed: false, created_at: 0, expires_in_sec: 100,
        media_url: '/api/projects/p1/evaluation/clips/c1/media',
      }
    }
    if (path.includes('/eligible-samples')) {
      return {
        project_id: 'p1', sampling_seed: 'd', sampling_rule_version: '1.0', limit: 5,
        items: [{
          item_id: 'i1', segment_id: 'seg-1', asset_id: 'a1', channel: 'static',
          result_id: 'r1', evidence_state: 'current',
          source_window: { start_abs_sec: 0, end_abs_sec: 4 },
          source_available: true, source_status: 'AVAILABLE', eligibility: 'eligible',
          eligible_for_planning: true, frame_ids: ['frame-1'],
          model: { provider: 'x', id: 'm', prompt_version: 'p' },
        }],
        controls: [],
        summary: {
          library_segments: 1, analysed_segments: 1, distinct_segments: 1,
          distinct_assets: 1, channel_counts: { static: 1 }, source_unavailable: 0,
          freshness_unverified: 0, item_count: 1,
        },
        limitations: [],
      }
    }
    return {}
  })
  wrap('/project/p1/evaluation/footage', <FootageReview />)
  const video = await screen.findByTestId('clip-video')
  const src = video.getAttribute('src') ?? ''
  expect(src).toContain('token=TEST-TOKEN')
  expect(src).not.toContain('token=&')
})


test('a frame that fails once is not hidden forever', async () => {
  // The real bug: onError set display:none permanently, so a frame that loaded
  // fine on the next render stayed invisible -- the reviewer saw no picture.
  vi.mocked(api).mockImplementation(async (path: string) => {
    if (path.includes('/summary')) return SUMMARY_NONE
    return SESSION
  })
  wrap('/project/p1/evaluation/rating?session=s1', <FootageRating />)
  const img = await screen.findByTestId('item-frame')
  fireEvent.error(img)
  expect(img.style.visibility).toBe('hidden')
  fireEvent.load(img)
  expect(img.style.visibility).toBe('visible')
  expect(img.style.display).not.toBe('none')
})

test('no frame id means a plain notice, not a broken image', async () => {
  const noFrame = {
    ...SESSION,
    items: [{ ...ITEM, frame_ids: [] }],
  }
  vi.mocked(api).mockImplementation(async (path: string) => {
    if (path.includes('/summary')) return SUMMARY_NONE
    return noFrame
  })
  wrap('/project/p1/evaluation/rating?session=s1', <FootageRating />)
  await screen.findByTestId('no-frame')
  expect(screen.queryByTestId('item-frame')).toBeNull()
})


test('the review page also shows the claims, not just the picture', async () => {
  // Landing on the review page without the claims makes "check this" impossible;
  // the old copy said "go look at another page", which is not an answer.
  vi.mocked(api).mockImplementation(async (path: string) => {
    if (path.includes('/clips')) {
      return {
        clip_id: 'c1', project_id: 'p1', segment_id: 'seg-1', asset_id: 'a1',
        status: 'ready', source_window: { start_abs_sec: 0, end_abs_sec: 4 },
        clip_start_abs_sec: 0, duration_sec: 4, audio_included: false,
        audio_note: '静音', max_clip_seconds: 15, source_signature_changed: false,
        segment_window_changed: false, created_at: 0, expires_in_sec: 100,
        media_url: '/api/projects/p1/evaluation/clips/c1/media',
      }
    }
    return {
      project_id: 'p1', sampling_seed: 'd', sampling_rule_version: '1.0', limit: 5,
      items: [{
        item_id: 'i1', segment_id: 'seg-1', asset_id: 'a1', channel: 'static',
        result_id: 'r1', evidence_state: 'current',
        source_window: { start_abs_sec: 0, end_abs_sec: 4 },
        source_available: true, source_status: 'AVAILABLE', eligibility: 'eligible',
        eligible_for_planning: true, frame_ids: ['frame-1'],
        model: { provider: 'x', id: 'm', prompt_version: 'p' },
        readings: { scene_tags: ['lake'], subjects: ['boats'] },
      }],
      controls: [],
      summary: {
        library_segments: 1, analysed_segments: 1, distinct_segments: 1,
        distinct_assets: 1, channel_counts: { static: 1 }, source_unavailable: 0,
        freshness_unverified: 0, item_count: 1,
      },
      limitations: [],
    }
  })
  wrap('/project/p1/evaluation/footage', <FootageReview />)
  const box = await screen.findByTestId('review-readings')
  expect(box.textContent).toContain('boats')
  expect(document.body.textContent).not.toContain('可以在剪辑草案页展开查看')
})


test('already-judged claims are redrawn after paging away and back', async () => {
  // The destructive bug: verdicts lived only in component state and were cleared
  // on page change, so the form looked empty, and re-picking a couple of claims
  // replaced the whole saved set -- silently destroying real judgements.
  const judged = {
    ...SESSION,
    items: [
      { ...ITEM, item_id: 'i1', claim_verdicts: [
        { key: 'subjects:0', verdict: 'wrong' as const },
        { key: 'subjects:1', verdict: 'right' as const },
      ] },
      { ...ITEM, item_id: 'i2', readings: { subjects: ['second shot'] } },
    ],
  }
  vi.mocked(api).mockImplementation(async (path: string) => {
    if (path.includes('/summary')) return SUMMARY_NONE
    return judged
  })
  wrap('/project/p1/evaluation/rating?session=s1', <FootageRating />)
  await screen.findByTestId('claim-subjects:0-wrong')
  // Go to the next item and back.
  fireEvent.click(screen.getByTestId('next-item'))
  await screen.findByTestId('claim-subjects:0')
  // Item 2 was never judged: its "wrong" button must not be selected.
  await waitFor(() =>
    expect(screen.getByTestId('claim-subjects:0-wrong').className).not.toContain('bg-accent'))
  fireEvent.click(screen.getByTestId('prev-item'))
  // The saved verdicts must reappear, not an empty form.
  const again = await screen.findByTestId('claim-subjects:0-wrong')
  expect(again.className).toContain('bg-accent')
})


test('the report says which unit the headline counts', async () => {
  // 46 judged sentences must not be labelled the same as 46 shots.
  vi.mocked(api).mockImplementation(async () => ({
    ...REPORT,
    scope: { n: 46, unit: '句', note: '小样本。' },
    sentences: { right: 44, wrong: 0, unsure: 2, judged: 46 },
  }))
  wrap('/project/p1/evaluation/report?session=s1', <EvaluationReport />)
  const scope = await screen.findByTestId('scope-line')
  expect(scope.textContent).toContain('46')
  expect(scope.textContent).toContain('句')
  expect(scope.textContent).toContain('逐句统计')
  const bd = screen.getByTestId('sentence-breakdown')
  expect(bd.textContent).toContain('判对 44')
  expect(bd.textContent).toContain('不确定 2')
})


test('an A/B shot offers its own picture, not just a timecode', async () => {
  // A blind review of prose is not a review of the cut: each shot must be
  // previewable, with the clip built for that exact window.
  const shot = {
    order: 1, segment_id: 'seg-aaaa', source_in_sec: 4, source_out_sec: 11,
    planned_duration_sec: 7, timeline_start_sec: 0, narrative_role: 'development',
    selection_reason: 'r', claims: [], needs_review: [], transition_hint: '',
    pacing_hint: '',
  }
  const side = {
    side: 'A' as const, sections: [], shots: [shot], total_duration_sec: 7,
    target_duration_sec: 7, duration_gap_sec: 0, storyline: {},
  }
  vi.mocked(api).mockImplementation(async (path: string) => {
    if (path.includes('/clips')) {
      return {
        clip_id: 'c1', project_id: 'p1', segment_id: 'seg-aaaa', asset_id: 'a1',
        status: 'ready', source_window: { start_abs_sec: 4, end_abs_sec: 11 },
        clip_start_abs_sec: 4, duration_sec: 7, audio_included: false,
        audio_note: '静音', max_clip_seconds: 15, source_signature_changed: false,
        segment_window_changed: false, created_at: 0, expires_in_sec: 100,
        media_url: '/api/projects/p1/evaluation/clips/c1/media',
      }
    }
    return {
      session_id: 'ab1', project_id: 'p1', status: 'IN_PROGRESS', schema: '1.0',
      A: side, B: { ...side, side: 'B' as const }, target_duration_sec: 7,
      revealed: false,
    }
  })
  wrap('/project/p1/evaluation/ab?session=ab1', <StorylineAB />)
  const load = await screen.findByTestId('clip-A-1-load')
  fireEvent.click(load)
  const video = await screen.findByTestId('clip-A-1')
  expect(video.getAttribute('src')).toContain('token=TEST-TOKEN')
  // The window it asked for is the shot's, not the whole segment.
  const call = vi.mocked(api).mock.calls.find(([p]) => String(p).includes('/clips'))
  expect(JSON.parse(String(call?.[1]?.body))).toMatchObject({
    segment_id: 'seg-aaaa', start_sec: 4, end_sec: 11,
  })
})


test('dimension scores are included in the submit payload', async () => {
  // The gap that let a real submission arrive with empty scores: the old test
  // only clicked a preference, never a dimension button, so "does clicking a
  // score actually reach the server" was never verified.
  const shot = {
    order: 1, segment_id: 'seg-a', source_in_sec: 0, source_out_sec: 4,
    planned_duration_sec: 4, timeline_start_sec: 0, narrative_role: 'development',
    selection_reason: 'r', claims: [], needs_review: [], transition_hint: '',
    pacing_hint: '',
  }
  const side = {
    side: 'A' as const, sections: [], shots: [shot], total_duration_sec: 4,
    target_duration_sec: 4, duration_gap_sec: 0, storyline: {},
  }
  let submitBody: Record<string, unknown> | null = null
  vi.mocked(api).mockImplementation(async (path: string, init?: RequestInit) => {
    if (init?.method === 'POST' && String(path).includes('/submit')) {
      submitBody = JSON.parse(String(init.body))
      return {
        session_id: 'ab1', project_id: 'p1', status: 'SUBMITTED', revealed: true,
        mapping: { A: 'offline_rules', B: 'model' },
        submission: submitBody, winner_mode: 'model', reviewers: 1,
        interpretation: '仅有 1 位评价者。', A: side, B: { ...side, side: 'B' as const },
      }
    }
    return {
      session_id: 'ab1', project_id: 'p1', status: 'IN_PROGRESS', schema: '1.0',
      A: side, B: { ...side, side: 'B' as const }, target_duration_sec: 4,
      revealed: false,
    }
  })
  wrap('/project/p1/evaluation/ab?session=ab1', <StorylineAB />)
  await screen.findByTestId('side-A')

  // REVIEW-02: every dimension must be scored. Fill the defaults first, then
  // set the specific values this test asserts, so the last click wins.
  scoreAll()
  fireEvent.click(screen.getByTestId('score-A-coherence-4'))
  fireEvent.click(screen.getByTestId('score-A-pacing-3'))
  fireEvent.click(screen.getByTestId('score-B-coherence-2'))
  fireEvent.click(screen.getByTestId('score-B-pacing-1'))
  fireEvent.click(screen.getByTestId('pref-B'))
  fireEvent.click(screen.getByTestId('submit-ab'))

  await waitFor(() => expect(submitBody).not.toBeNull())
  expect(submitBody!.preference).toBe('B')
  expect(submitBody!.a_scores).toMatchObject({ coherence: 4, pacing: 3 })
  expect(submitBody!.b_scores).toMatchObject({ coherence: 2, pacing: 1 })
})


test('the server-served dimension set drives the score buttons', async () => {
  // GATE-02-C: the component used to hard-code the four v1 dimensions, so a new
  // nine-dimension session would have been unsubmittable -- the client would
  // send `coherence` and the server would reject it. This drives the served set.
  const shot = {
    order: 1, segment_id: 'seg-a', source_in_sec: 0, source_out_sec: 4,
    planned_duration_sec: 4, timeline_start_sec: 0, narrative_role: 'development',
    selection_reason: 'r', claims: [], needs_review: [], transition_hint: '',
    pacing_hint: '',
  }
  const side = {
    side: 'A' as const, sections: [], shots: [shot], total_duration_sec: 4,
    target_duration_sec: 4, duration_gap_sec: 0, storyline: {},
  }
  const rating = {
    dimension_set: '2.0',
    scale: '0..4',
    dimensions: [
      { dimension: 'content_recognition', label: '内容识别', weight: 0.2, required: true },
      { dimension: 'film_structure', label: '成片结构', weight: 0, required: true },
    ],
  }
  let submitBody: Record<string, unknown> | null = null
  vi.mocked(api).mockImplementation(async (path: string, init?: RequestInit) => {
    if (init?.method === 'POST' && String(path).includes('/submit')) {
      submitBody = JSON.parse(String(init.body))
      return {
        session_id: 'ab1', project_id: 'p1', status: 'SUBMITTED', revealed: true,
        mapping: { A: 'offline_rules', B: 'model' }, rating,
        submission: submitBody, winner_mode: 'model', reviewers: 1,
        interpretation: '仅有 1 位评价者。', A: side, B: { ...side, side: 'B' as const },
      }
    }
    return {
      session_id: 'ab1', project_id: 'p1', status: 'IN_PROGRESS', schema: '1.1',
      A: side, B: { ...side, side: 'B' as const }, target_duration_sec: 4,
      rating, revealed: false,
    }
  })
  wrap('/project/p1/evaluation/ab?session=ab1', <StorylineAB />)
  await screen.findByTestId('side-A')

  // The served dimensions are rendered...
  expect(screen.getByTestId('score-A-content_recognition-4')).toBeTruthy()
  // ...and the zero-weight one is still offered, not hidden.
  expect(screen.getByTestId('score-A-film_structure-3')).toBeTruthy()
  // The old hard-coded dimension is gone.
  expect(screen.queryByTestId('score-A-coherence-4')).toBeNull()

  fireEvent.click(screen.getByTestId('score-A-content_recognition-4'))
  fireEvent.click(screen.getByTestId('score-B-film_structure-2'))
  // REVIEW-02: every required dimension must be scored before submitting;
  // the zero-weight one (film_structure) is included.
  fireEvent.click(screen.getByTestId('score-A-film_structure-2'))
  fireEvent.click(screen.getByTestId('score-B-content_recognition-2'))
  scoreAll()
  fireEvent.click(screen.getByTestId('pref-A'))
  fireEvent.click(screen.getByTestId('submit-ab'))

  await waitFor(() => expect(submitBody).not.toBeNull())
  expect(submitBody!.a_scores).toMatchObject({ content_recognition: 4 })
  expect(submitBody!.b_scores).toMatchObject({ film_structure: 2 })
})


test('a second submit explains itself instead of saying "failed"', async () => {
  // The reviewer saw "提交失败：请重试" for something that had already succeeded
  // and can never succeed again. A 409 must read as "already submitted".
  const side = {
    side: 'A' as const, sections: [], shots: [], total_duration_sec: 4,
    target_duration_sec: 4, duration_gap_sec: 0, storyline: {},
  }
  vi.mocked(api).mockImplementation(async (path: string, init?: RequestInit) => {
    if (init?.method === 'POST' && String(path).includes('/submit')) {
      throw Object.assign(new Error('409'), {
        status: 409, detail: { code: 'AB_ALREADY_SUBMITTED', message: 'immutable' },
      })
    }
    return {
      session_id: 'ab1', project_id: 'p1', status: 'IN_PROGRESS', schema: '1.0',
      A: side, B: { ...side, side: 'B' as const }, target_duration_sec: 4,
      revealed: false,
    }
  })
  wrap('/project/p1/evaluation/ab?session=ab1', <StorylineAB />)
  await screen.findByTestId('side-A')
  scoreAll()
  fireEvent.click(screen.getByTestId('pref-B'))
  fireEvent.click(screen.getByTestId('submit-ab'))

  const note = await screen.findByTestId('already-submitted')
  expect(note.textContent).toContain('已经提交过')
  // And it must NOT look like a retryable failure.
  expect(screen.queryByTestId('submit-error')).toBeNull()
  expect(note.textContent).not.toContain('请重试')
})
