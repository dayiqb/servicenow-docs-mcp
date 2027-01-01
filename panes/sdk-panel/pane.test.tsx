import { expect, test } from 'claude-code/testing'

const PANE = {
  plugin: 'servicenow-docs',
  component: 'Pane',
  requestId: 'sdk-panel',
  props: {
    title: 'ServiceNow SDK',
    isFocused: false,
    bodyColumns: 70,
    placement: 'dock',
    scroll: { offset: 0, bodyRows: 40 },
    view: {},
  },
} as const

test('the pane opens on Setup and moves between screens, on terminal and desktop', { options: { sdk_panel: true } }, async $ => {
  for (const surface of ['terminal', 'desktop'] as const) {
    const ui = await $.ui.mount({ ...PANE, surface })

    // Nothing has been read yet: the SDK is not known, so the checks say so, with Refresh beside their title.
    expect((await ui.find({ type: 'Text', text: /^Checks, \d to fix$/ }))?.text).toMatch(/^Checks, \d to fix$/)
    expect(await ui.find({ key: 'refresh' })).toBeTruthy()

    await ui.press({ key: 'tab-commands' })
    expect(await ui.find({ key: 'command-search' })).toBeTruthy()
    expect(await ui.find({ key: 'cmd-install' })).toBeTruthy()

    await ui.press({ key: 'tab-explain' })
    expect(await ui.find({ key: 'topic-search' })).toBeTruthy()

    await ui.press({ key: 'tab-setup' })
    await ui.unmount()
  }
})

test('a command opens its detail with the command line and no run without a confirmation', { options: { sdk_panel: true } }, async ($, on) => {
  let started = 0
  on('process.spawn', async function* () {
    started += 1
    return { value: { code: 0, signal: null } }
  })
  // The help of the command is asked for when it opens; answer with none.
  on('process.run', () => ({ value: { exitCode: 1, stdout: '', stderr: 'no help', isStdoutTruncated: false, isStderrTruncated: false } }))

  const ui = await $.ui.mount({ ...PANE, surface: 'desktop' })
  await ui.press({ key: 'tab-commands' })
  await ui.press({ key: 'cmd-build' })
  expect((await ui.find({ type: 'Text', text: /^Build$/ }))?.text).toBe('Build')
  expect(await ui.find({ key: 'run' })).toBeTruthy()
  expect(started).toBe(0)
  await ui.press({ key: 'back-commands' })
  await ui.press({ key: 'tab-setup' })
  await ui.unmount()
})

test('in a wide pane the list stays beside the detail; in a narrow one the detail takes its place', { options: { sdk_panel: true } }, async ($, on) => {
  on('process.run', () => ({ value: { exitCode: 1, stdout: '', stderr: 'no help', isStdoutTruncated: false, isStderrTruncated: false } }))

  const wide = await $.ui.mount({ ...PANE, props: { ...PANE.props, bodyColumns: 120 }, surface: 'desktop' })
  await wide.press({ key: 'tab-commands' })
  await wide.press({ key: 'cmd-query' })
  expect(await wide.find({ key: 'run' })).toBeTruthy()
  expect(await wide.find({ key: 'cmd-install' })).toBeTruthy()
  expect(await wide.find({ key: 'back-commands' })).toBeFalsy()
  await wide.unmount()

  const narrow = await $.ui.mount({ ...PANE, surface: 'desktop' })
  expect(await narrow.find({ key: 'run' })).toBeTruthy()
  expect(await narrow.find({ key: 'cmd-install' })).toBeFalsy()
  await narrow.press({ key: 'back-commands' })
  expect(await narrow.find({ key: 'cmd-install' })).toBeTruthy()
  await narrow.press({ key: 'tab-setup' })
  await narrow.unmount()
})

test('the effect filter narrows the command list', { options: { sdk_panel: true } }, async $ => {
  const ui = await $.ui.mount({ ...PANE, surface: 'desktop' })
  await ui.press({ key: 'tab-commands' })
  expect(await ui.find({ key: 'cmd-build' })).toBeTruthy()
  await ui.select({ key: 'effect-filter', value: 'changes-instance' })
  expect(await ui.find({ key: 'cmd-build' })).toBeFalsy()
  expect(await ui.find({ key: 'cmd-install' })).toBeTruthy()
  await ui.select({ key: 'effect-filter', value: 'all' })
  expect(await ui.find({ key: 'cmd-build' })).toBeTruthy()
  await ui.press({ key: 'tab-setup' })
  await ui.unmount()
})

test('a command has one sign: where it goes, or a warning for Install and Run script', { options: { sdk_panel: true } }, async $ => {
  const ui = await $.ui.mount({ ...PANE, surface: 'desktop' })
  await ui.press({ key: 'tab-commands' })
  // A desktop draws the sign as a picture; what it says is its alt text.
  const sign = async (id: string) => ((await ui.find({ key: `sign-${id}` })) as any)?.children?.[0]?.props?.alt
  expect(await sign('build')).toBe('Stays on this computer')
  expect(await sign('download')).toBe('Contacts an instance')
  expect(await sign('query')).toBe('Contacts an instance')
  expect(await sign('cicd-publish')).toBe('Contacts an instance')
  expect(await sign('install')).toBe('Warning: changes an instance')
  expect(await sign('exec')).toBe('Danger: runs a script on an instance')
  // The picture keeps its size however long the text beside it is.
  expect(((await ui.find({ key: 'sign-build' })) as any)?.props?.flexShrink).toBe(0)
  await ui.press({ key: 'tab-setup' })
  await ui.unmount()

  // A terminal draws no pictures: the sign is a character.
  const terminal = await $.ui.mount({ ...PANE, surface: 'terminal' })
  await terminal.press({ key: 'tab-commands' })
  expect((await terminal.find({ key: 'sign-build' }))?.text).toBe('\u25A1')
  expect((await terminal.find({ key: 'sign-query' }))?.text).toBe('\u25CB')
  expect(((await terminal.find({ key: 'sign-exec' })) as any)?.children?.[0]?.props?.color).toBe('error')
  expect(((await terminal.find({ key: 'sign-install' })) as any)?.children?.[0]?.props?.color).toBe('warning')
  await terminal.press({ key: 'tab-setup' })
  await terminal.unmount()
})

test('search and filter are one line with no label and no button, and the screens have no track', { options: { sdk_panel: true } }, async $ => {
  const ui = await $.ui.mount({ ...PANE, surface: 'desktop' })
  await ui.press({ key: 'tab-commands' })
  const field = (await ui.find({ key: 'command-search' })) as any
  // One line, so it is as tall as the filter beside it; no submit label is what leaves the button out.
  expect(field?.props?.rows).toBeUndefined()
  expect(field?.props?.submitLabel).toBeUndefined()
  expect(await ui.find({ key: 'effect-filter' })).toBeTruthy()
  expect(await ui.find({ type: 'Text', text: 'Find' })).toBeFalsy()
  // Nothing in the pane has a background: the screens stand without a track.
  const tree = JSON.stringify(await ui.find({ type: 'Box' }))
  expect(tree).toContain('tab-commands')
  // Nothing on the list has a background: only a command's note, in its detail, is tinted.
  expect(tree).not.toContain('backgroundColor')
  await ui.press({ key: 'tab-setup' })
  await ui.unmount()
})

test('in a narrow pane a command row has no words at its end, so nothing runs past the frame', { options: { sdk_panel: true } }, async $ => {
  const wide = await $.ui.mount({ ...PANE, surface: 'desktop' })
  await wide.press({ key: 'tab-commands' })
  expect(await wide.find({ type: 'Text', text: 'cicd install' })).toBeTruthy()
  await wide.press({ key: 'tab-setup' })
  await wide.unmount()

  const narrow = await $.ui.mount({ ...PANE, props: { ...PANE.props, bodyColumns: 36 }, surface: 'desktop' })
  await narrow.select({ key: 'screens-more', value: 'commands' })
  expect(await narrow.find({ key: 'cmd-cicd-install' })).toBeTruthy()
  expect(await narrow.find({ type: 'Text', text: 'cicd install' })).toBeFalsy()
  await narrow.press({ key: 'tab-setup' })
  await narrow.unmount()
})

test('the commands are in five groups, each command in one', { options: { sdk_panel: true } }, async $ => {
  const ui = await $.ui.mount({ ...PANE, surface: 'desktop' })
  await ui.press({ key: 'tab-commands' })
  for (const group of ['Project', 'Metadata', 'Installation', 'Instance data', 'CI/CD']) {
    expect((await ui.find({ type: 'Text', text: group }))?.text).toBe(group)
  }
  await ui.press({ key: 'tab-setup' })
  await ui.unmount()
})

test('in a middling pane the first three are tabs and the rest are under More', { options: { sdk_panel: true } }, async $ => {
  const ui = await $.ui.mount({ ...PANE, props: { ...PANE.props, bodyColumns: 53 }, surface: 'desktop' })
  for (const screen of ['setup', 'instances', 'commands']) expect(await ui.find({ key: `tab-${screen}` })).toBeTruthy()
  expect(await ui.find({ key: 'tab-aiux' })).toBeFalsy()
  expect(await ui.find({ key: 'screens-more' })).toBeTruthy()

  await ui.select({ key: 'screens-more', value: 'aiux' })
  expect((await ui.find({ type: 'Text', text: /No AIUX project/ }))?.text).toBe('No AIUX project here')
  await ui.press({ key: 'tab-setup' })
  await ui.unmount()
})

test('a narrow pane shows the tabs that fit, down to one, beside the menu for the rest', { options: { sdk_panel: true } }, async $ => {
  const ui = await $.ui.mount({ ...PANE, props: { ...PANE.props, bodyColumns: 36 }, surface: 'desktop' })
  expect(await ui.find({ key: 'tab-setup' })).toBeTruthy()
  expect(await ui.find({ key: 'tab-instances' })).toBeFalsy()
  expect(await ui.find({ key: 'screens-more' })).toBeTruthy()
  expect(await ui.find({ key: 'screen' })).toBeFalsy()
  await ui.unmount()
})

test('in a pane too narrow for one tab and a menu, one picker holds every screen', { options: { sdk_panel: true } }, async $ => {
  const ui = await $.ui.mount({ ...PANE, props: { ...PANE.props, bodyColumns: 24 }, surface: 'desktop' })
  expect(await ui.find({ key: 'screen' })).toBeTruthy()
  expect(await ui.find({ key: 'tab-setup' })).toBeFalsy()
  expect(await ui.find({ key: 'screens-more' })).toBeFalsy()
  await ui.select({ key: 'screen', value: 'explain' })
  expect(await ui.find({ key: 'topic-search' })).toBeTruthy()
  await ui.select({ key: 'screen', value: 'setup' })
  await ui.unmount()
})

test('in a pane wide enough, all five are tabs and there is no More', { options: { sdk_panel: true } }, async $ => {
  const ui = await $.ui.mount({ ...PANE, surface: 'desktop' })
  for (const screen of ['setup', 'instances', 'commands', 'explain', 'aiux']) {
    expect(await ui.find({ key: `tab-${screen}` })).toBeTruthy()
  }
  expect(await ui.find({ key: 'screens-more' })).toBeFalsy()
  await ui.unmount()
})

test('a version row says a newer version is out and offers Update, only when one is', { options: { sdk_panel: true } }, async ($, on) => {
  const stored = {
    isLoading: false,
    cwd: '/',
    nodeVersion: 'v26.8.1',
    sdkVersion: '4.14.0',
    sdkError: null,
    telemetry: true,
    topics: [],
    topicText: {},
    instances: [],
    instancesError: null,
    helps: {},
    aiux: null,
    run: null,
    docs: null,
    docsFolder: '',
    docsHits: {},
    latest: undefined as Record<string, string> | undefined,
  }
  on('state.get', (_, e, next) => (e.key === 'data' ? { value: { value: { shape: 'data-2', value: stored }, version: 1 } } : next(e)))
  const marks = async (latest: Record<string, string> | undefined) => {
    stored.latest = latest
    const ui = await $.ui.mount({ ...PANE, surface: 'desktop' })
    const found = {
      out: Boolean(await ui.find({ type: 'Text', text: '4.15.0 is out' })),
      update: Boolean(await ui.find({ key: 'update-sdk' })),
    }
    // One list: the tools without a check are in it, and there is no second section.
    expect(Boolean(await ui.find({ type: 'Text', text: 'Panel' }))).toBe(true)
    expect(Boolean(await ui.find({ type: 'Text', text: 'Versions' }))).toBe(false)
    expect(Boolean(await ui.find({ key: 'check-updates' }))).toBe(true)
    expect(Boolean(await ui.find({ key: 'refresh' }))).toBe(true)
    await ui.unmount()
    return found
  }

  // Not asked yet, and asked with nothing newer: nothing is out and nothing to press.
  // (The mark itself is not looked for: a check in Checks can carry the same one.)
  expect(await marks(undefined)).toEqual({ out: false, update: false })
  expect(await marks({ 'ServiceNow SDK': '4.14.0' })).toEqual({ out: false, update: false })
  // A newer SDK is out: the row says so and has Update.
  expect(await marks({ 'ServiceNow SDK': '4.15.0' })).toEqual({ out: true, update: true })
})

test('in a folder that holds several projects, AIUX and Commands ask which one, and init is offered only where there is none', { options: { sdk_panel: true } }, async ($, on) => {
  const projects = [
    { folder: '/ws/sg-resource-booking', path: 'sg-resource-booking', isAiux: false, isFluent: true },
    { folder: '/ws/skygard-avs-aiux', path: 'skygard-avs-aiux', isAiux: true, isFluent: true },
  ]
  const stored = {
    isLoading: false,
    cwd: '/ws',
    workspace: '/ws',
    projects,
    projectChoice: 'pick',
    nodeVersion: 'v26.8.1',
    sdkVersion: '4.14.0',
    sdkError: null,
    telemetry: true,
    topics: [],
    topicText: {},
    instances: [],
    instancesError: null,
    // The help of Build is already read, so opening it writes nothing to this fixed state.
    helps: { build: { parameters: [], options: [], subcommands: [] } },
    aiux: null,
    run: null,
    docs: null,
    docsFolder: '',
    docsHits: {},
  } as Record<string, unknown>
  on('state.get', (_, e, next) => (e.key === 'data' ? { value: { value: { shape: 'data-2', value: stored }, version: 1 } } : next(e)))
  const screen = async (name: string) => {
    const ui = await $.ui.mount({ ...PANE, surface: 'desktop' })
    if (name === 'aiux') await ui.press({ key: 'tab-aiux' })
    if (name === 'build') {
      await ui.press({ key: 'tab-commands' })
      await ui.press({ key: 'cmd-build' })
    }
    const found = {
      picker: Boolean(await ui.find({ key: 'project' })),
      init: Boolean(await ui.find({ key: 'copy-aiux-init' })),
    }
    await ui.unmount()
    return found
  }

  // Several and none picked: Setup, AIUX and a command that needs a project ask; nothing offers init.
  expect(await screen('setup')).toEqual({ picker: true, init: false })
  expect(await screen('aiux')).toEqual({ picker: true, init: false })
  expect(await screen('build')).toEqual({ picker: true, init: false })

  // A project that is not an AIUX app is picked: AIUX says so and still lets you pick, without init.
  Object.assign(stored, { cwd: '/ws/sg-resource-booking', projectChoice: 'chosen' })
  expect(await screen('aiux')).toEqual({ picker: true, init: false })

  // No project in the folder or under it: init is offered and there is nothing to pick.
  Object.assign(stored, { cwd: '/ws', projects: [], projectChoice: 'none' })
  expect(await screen('aiux')).toEqual({ picker: false, init: true })
})

test('an AIUX project shows its facts one per row, each named', { options: { sdk_panel: true } }, async ($, on) => {
  const stored = {
    isLoading: false,
    cwd: '/ws/app',
    workspace: '/ws/app',
    projects: [{ folder: '/ws/app', path: '', isAiux: true, isFluent: true }],
    projectChoice: 'one',
    nodeVersion: 'v26.8.1',
    sdkVersion: '4.14.0',
    sdkError: null,
    telemetry: true,
    topics: [],
    topicText: {},
    instances: [],
    instancesError: null,
    helps: {},
    aiux: {
      isAiux: true,
      name: 'Skygard AVS',
      srcDir: '.',
      pattern: 'production',
      version: '1.0.0',
      framework: '@servicenow/aiux 23.12.0',
      scope: 'x_skyas_avs',
      checks: [],
      pages: [],
      widgets: [],
      components: [],
      scripts: [],
    },
    run: null,
    docs: null,
    docsFolder: '',
    docsHits: {},
  }
  on('state.get', (_, e, next) => (e.key === 'data' ? { value: { value: { shape: 'data-2', value: stored }, version: 1 } } : next(e)))
  const ui = await $.ui.mount({ ...PANE, surface: 'desktop' })
  await ui.press({ key: 'tab-aiux' })
  for (const [name, value] of [
    ['Folder', '/ws/app'],
    ['Source folder', 'Project root'],
    ['Version', '1.0.0'],
    ['AIUX package', '@servicenow/aiux 23.12.0'],
    ['Pattern', 'Production'],
    ['Scope', 'x_skyas_avs'],
  ]) {
    expect((await ui.find({ type: 'Text', text: name }))?.text).toBe(name)
    expect((await ui.find({ type: 'Text', text: value }))?.text).toBe(value)
  }
  // No line that runs the facts together.
  expect(await ui.find({ type: 'Text', text: /Source \.|production pattern/ })).toBeFalsy()
  await ui.unmount()
})

test('a long topic name is cut to fit a narrow list', { options: { sdk_panel: true } }, async ($, on) => {
  const long = 'building-ai-agents-advanced-guide'
  // What an earlier load stored: two topics, one with a long name.
  const stored = {
    isLoading: false,
    cwd: '/',
    nodeVersion: 'v26.8.1',
    sdkVersion: '4.14.0',
    sdkError: null,
    telemetry: true,
    topics: [
      { name: long, kind: 'guide', title: 'building-ai-agents-advanced', keywords: [] },
      { name: 'table-api', kind: 'api', title: 'table', keywords: [] },
    ],
    topicText: {},
    instances: [],
    instancesError: null,
    helps: {},
    aiux: null,
    run: null,
    docs: null,
    docsFolder: '',
    docsHits: {},
  }
  on('state.get', (_, e, next) => (e.key === 'data' ? { value: { value: { shape: 'data-2', value: stored }, version: 1 } } : next(e)))

  const ui = await $.ui.mount({ ...PANE, props: { ...PANE.props, bodyColumns: 40 }, surface: 'desktop' })
  await ui.select({ key: 'screens-more', value: 'explain' })
  const row = await ui.find({ key: `topic-${long}` })
  expect(row?.text?.endsWith('…')).toBe(true)
  expect((row?.text ?? '').length).toBeLessThan(long.length)
  expect((await ui.find({ key: 'topic-table-api' }))?.text).toBe('table-api')
  await ui.press({ key: 'tab-setup' })
  await ui.unmount()
})

test('what a docs lookup found is under the topic\'s actions, in a wide pane and a narrow one', { options: { sdk_panel: true } }, async ($, on) => {
  const stored = {
    isLoading: false,
    cwd: '/',
    nodeVersion: 'v26.8.1',
    sdkVersion: '4.14.0',
    sdkError: null,
    telemetry: true,
    topics: [{ name: 'table-api', kind: 'api', title: 'table', keywords: [] }],
    topicText: { 'table-api': 'A table.' },
    instances: [],
    instancesError: null,
    helps: {},
    aiux: null,
    run: null,
    docs: { kind: 'folder', folder: '/docs', version: '2.0.0' },
    docsFolder: '',
    docsHits: { 'table-api': [{ id: 'australia:a.md::B', title: 'Define a table', heading: 'Define a table > Procedure', snippet: 'Define a table > Procedure A table holds records.', url: '' }] },
  }
  on('state.get', (_, e, next) => (e.key === 'data' ? { value: { value: { shape: 'data-2', value: stored }, version: 1 } } : next(e)))

  const wide = await $.ui.mount({ ...PANE, props: { ...PANE.props, bodyColumns: 120 }, surface: 'desktop' })
  await wide.press({ key: 'tab-explain' })
  await wide.press({ key: 'topic-table-api' })
  expect(await wide.find({ key: 'docs' })).toBeTruthy()
  expect(await wide.find({ key: 'docs-column' })).toBeFalsy()
  // A passage is a closed row; opened, it shows its summary and can be read whole.
  expect((await wide.find({ key: 'hit-0' }))?.text).toBe('\u23F5  Define a table')
  expect(await wide.find({ key: 'read-0' })).toBeFalsy()
  await wide.press({ key: 'hit-0' })
  expect(await wide.find({ type: 'Text', text: 'A table holds records.' })).toBeTruthy()
  expect(await wide.find({ key: 'read-0' })).toBeTruthy()
  await wide.press({ key: 'hit-0' })
  expect(await wide.find({ key: 'read-0' })).toBeFalsy()
  await wide.press({ key: 'tab-setup' })
  await wide.unmount()

  const narrow = await $.ui.mount({ ...PANE, props: { ...PANE.props, bodyColumns: 40 }, surface: 'desktop' })
  await narrow.select({ key: 'screens-more', value: 'explain' })
  expect(await narrow.find({ key: 'docs-column' })).toBeFalsy()
  expect((await narrow.find({ key: 'hit-0' }))?.text).toBe('\u23F5  Define a table')
  // The way back says where it goes, and all of it can be pressed.
  expect((await narrow.find({ key: 'back-topics' }))?.text).toBe('\u2039  Back to topics')
  await narrow.press({ key: 'back-topics' })
  await narrow.press({ key: 'tab-setup' })
  await narrow.unmount()
})

test('in a wide pane the screens are a rail, and every one is a tab', { options: { sdk_panel: true } }, async $ => {
  const ui = await $.ui.mount({ ...PANE, props: { ...PANE.props, bodyColumns: 120 }, surface: 'desktop' })
  for (const screen of ['setup', 'instances', 'commands', 'explain', 'aiux']) {
    expect(await ui.find({ key: `tab-${screen}` })).toBeTruthy()
  }
  expect(await ui.find({ key: 'screens-more' })).toBeFalsy()
  await ui.press({ key: 'tab-instances' })
  expect((await ui.find({ type: 'Text', text: /^Instances$/ }))?.text).toBe('Instances')
  await ui.press({ key: 'tab-setup' })
  await ui.unmount()
})

test('the probe draws on a desktop and in a terminal', { options: { sdk_panel: true } }, async ($, on) => {
  // What an earlier session left: the probe as the screen that is open.
  on('state.get', (_, e, next) => (e.key === 'view' ? { value: { value: { shape: 'view-3', value: { screen: 'probe' } }, version: 1 } } : next(e)))
  for (const surface of ['desktop', 'terminal'] as const) {
    const ui = await $.ui.mount({ ...PANE, surface })
    expect((await ui.find({ type: 'Text', text: 'What this surface draws' }))?.text).toBe('What this surface draws')
    expect(await ui.find({ key: 'probe-rows-4' })).toBeTruthy()
    await ui.unmount()
  }
})

// ---- the answers of the confirmation dialog

const TWO_INSTANCES = {
  isLoading: false,
  cwd: '/ws/app',
  workspace: '/ws/app',
  projects: [{ folder: '/ws/app', path: '', isAiux: false, isFluent: true }],
  projectChoice: 'one',
  nodeVersion: 'v26.8.1',
  sdkVersion: '4.15.0',
  sdkError: null,
  telemetry: true,
  topics: [],
  topicText: {},
  instances: [
    { alias: 'main', host: 'https://main.example.com', signIn: 'oauth', isDefault: true },
    { alias: 'spare', host: 'https://spare.example.com', signIn: 'oauth', isDefault: false },
  ],
  instancesError: null,
  helps: {},
  aiux: null,
  run: null,
  docs: null,
  docsFolder: '',
  docsHits: {},
  latest: undefined,
}

/**
 * Stands for the SDK and the host's dialog: no real command runs. `reply` is
 * what the person answers; null is a dismissed dialog.
 */
function standIns(on: any) {
  const seen = {
    reply: null as string | null,
    asked: [] as { question: string; labels: string[] }[],
    ran: [] as string[],
    toasts: [] as string[],
    /** The panel's data as it was, both instances in it, with `change` on top. */
    reset: (change: Record<string, unknown> = {}) => {
      data = { shape: 'data-2', value: { ...TWO_INSTANCES, ...change } }
      version += 1
    },
  }
  let data: unknown = { shape: 'data-2', value: TWO_INSTANCES }
  let version = 1
  on('state.get', (_: unknown, e: any, next: any) => (e.key === 'data' ? { value: { value: data, version } } : next(e)))
  on('state.set', (_: unknown, e: any, next: any) => {
    if (e.key !== 'data') return next(e)
    data = e.value
    version += 1
    return { value: { isSet: true, version } }
  })
  on('ui.copy', () => ({ value: { isCopied: true } }))
  // After a removal the panel reads the setup again, from a computer with nothing on it.
  on('session.cwd', () => ({ value: '/ws/app' }))
  on('env.get', () => ({ value: undefined }))
  on('store.get', () => ({ value: undefined }))
  on('tool.call', { tool: 'AskUserQuestion' }, (_: unknown, e: any) => {
    const [question] = e.questions
    seen.asked.push({ question: question.question, labels: question.options.map((one: any) => one.label) })
    if (seen.reply === null) return { deny: 'dismissed' }
    return { result: { questions: e.questions, answers: { [question.question]: seen.reply } } }
  })
  on('process.run', (_: unknown, e: any) => {
    seen.ran.push(e.argv.join(' '))
    return { value: { exitCode: 0, stdout: '', stderr: '', isStdoutTruncated: false, isStderrTruncated: false } }
  })
  on('process.spawn', async function* (_: unknown, e: any) {
    seen.ran.push(e.argv.join(' '))
    return { value: { code: 0, signal: null } }
  })
  on('ui.toast', (_: unknown, e: any) => {
    seen.toasts.push(e.text)
    return { value: undefined }
  })
  return seen
}

test('Remove has a button that removes, and no other answer does', { options: { sdk_panel: true } }, async ($, on) => {
  const seen = standIns(on)
  const removed = () => seen.ran.filter(line => line.includes('--delete'))
  for (const surface of ['terminal', 'desktop'] as const) {
    seen.reset()
    const ui = await $.ui.mount({ ...PANE, surface })
    await ui.press({ key: 'tab-instances' })

    for (const reply of ['Cancel', 'Copy command', 'yes', null]) {
      seen.ran.length = 0
      seen.toasts.length = 0
      seen.reply = reply
      await ui.press({ key: 'remove-spare' })
      expect(removed()).toEqual([])
      // Whatever the answer was, the person is told what came of it.
      expect(seen.toasts).toEqual([reply === 'Copy command' ? 'Command copied' : 'Nothing was removed'])
    }

    seen.ran.length = 0
    seen.reply = 'Remove'
    await ui.press({ key: 'remove-spare' })
    expect(removed()).toEqual(['now-sdk auth --delete spare'])

    const last = seen.asked[seen.asked.length - 1]!
    expect(last.labels).toEqual(['Remove', 'Copy command', 'Cancel'])
    expect(last.question).toContain('now-sdk auth --delete spare')
    expect(last.question).not.toContain('Other')
    await ui.press({ key: 'tab-setup' })
    await ui.unmount()
  }
})

test('Install runs only when the alias is typed, and the dialog says so without naming a field', { options: { sdk_panel: true } }, async ($, on) => {
  const seen = standIns(on)
  const installed = () => seen.ran.filter(line => line.startsWith('now-sdk install') && !line.includes('--help'))
  const ui = await $.ui.mount({ ...PANE, surface: 'desktop' })
  await ui.press({ key: 'tab-commands' })
  await ui.press({ key: 'cmd-install' })

  // "Run" typed in the free text is not the alias.
  for (const reply of ['Cancel', 'Copy command', 'spare', 'Run', null]) {
    seen.ran.length = 0
    seen.toasts.length = 0
    seen.reply = reply
    await ui.press({ key: 'run' })
    expect(installed()).toEqual([])
    expect(seen.toasts).toEqual([reply === 'Copy command' ? 'Command copied' : 'Nothing was run'])
  }

  seen.ran.length = 0
  seen.reply = ' main '
  await ui.press({ key: 'run' })
  expect(installed()).toHaveLength(1)

  const last = seen.asked[seen.asked.length - 1]!
  expect(last.labels).toEqual(['Cancel', 'Copy command'])
  expect(last.question).toContain('main (https://main.example.com)')
  expect(last.question).toContain('type main as your own answer')
  expect(last.question).not.toContain('Other')
  await ui.press({ key: 'back-commands' })
  await ui.press({ key: 'tab-setup' })
  await ui.unmount()
})

test('Run script runs only when the alias is typed', { options: { sdk_panel: true } }, async ($, on) => {
  const seen = standIns(on)
  const executed = () => seen.ran.filter(line => line.startsWith('now-sdk exec') && !line.includes('--help'))
  const ui = await $.ui.mount({ ...PANE, surface: 'desktop' })
  await ui.press({ key: 'tab-commands' })
  await ui.press({ key: 'cmd-exec' })
  for (const reply of ['Cancel', 'spare', 'Run', null]) {
    seen.reply = reply
    await ui.press({ key: 'run' })
    expect(executed()).toEqual([])
  }
  seen.reply = 'main'
  await ui.press({ key: 'run' })
  expect(executed()).toHaveLength(1)
  await ui.press({ key: 'back-commands' })
  await ui.press({ key: 'tab-setup' })
  await ui.unmount()
})

// ---- the output of a run

const AIUX_PROJECT = {
  isAiux: true,
  name: 'Sample',
  srcDir: '.',
  pattern: 'production',
  version: '1.0.0',
  framework: '@servicenow/aiux 22.0.0',
  frameworkName: '@servicenow/aiux',
  frameworkInstalled: '22.0.0',
  manager: 'pnpm',
  followsLatest: ['@servicenow/agent-pack-aiux', 'typescript'],
  scope: 'x_sample',
  checks: [],
  pages: [],
  widgets: [],
  components: [],
  scripts: ['build'],
}

test('the output of a run is closed on every screen that shows it, once the run has ended', { options: { sdk_panel: true } }, async ($, on) => {
  const seen = standIns(on)
  const places = [
    { commandId: 'update-sdk', open: ['tab-setup'], back: [] },
    { commandId: 'build', open: ['tab-commands', 'cmd-build'], back: ['back-commands'] },
    { commandId: 'script-build', open: ['tab-aiux'], back: [] },
  ]
  for (const surface of ['terminal', 'desktop'] as const) {
    for (const { commandId, open, back } of places) {
      const run = { commandId, line: 'x', output: 'one line', exitCode: null as number | null, isRunning: true }
      const aiux = AIUX_PROJECT
      seen.reset({ run, aiux })
      // Wide enough that every screen is a tab.
      const ui = await $.ui.mount({ ...PANE, props: { ...PANE.props, bodyColumns: 90 }, surface })
      for (const key of open) await ui.press({ key })
      expect(await ui.find({ type: 'Text', text: 'Running\u2026' })).toBeTruthy()
      expect(await ui.find({ key: 'output-close' })).toBeFalsy()
      await ui.unmount()

      // Ended, with nothing printed: there is nothing to copy, but it can be closed.
      seen.reset({ run: { ...run, output: '', exitCode: 0, isRunning: false }, aiux })
      const ended = await $.ui.mount({ ...PANE, props: { ...PANE.props, bodyColumns: 90 }, surface })
      expect(await ended.find({ type: 'Text', text: 'Finished' })).toBeTruthy()
      expect(await ended.find({ key: 'output-copy' })).toBeFalsy()
      await ended.press({ key: 'output-close' })
      await ended.unmount()

      // The stand-in for the state redraws nothing by itself, so the pane is drawn anew.
      const closed = await $.ui.mount({ ...PANE, props: { ...PANE.props, bodyColumns: 90 }, surface })
      expect(await closed.find({ type: 'Text', text: 'Finished' })).toBeFalsy()
      expect(await closed.find({ key: 'output-close' })).toBeFalsy()
      for (const key of back) if (await closed.find({ key })) await closed.press({ key })
      await closed.press({ key: 'tab-setup' })
      await closed.unmount()
    }
  }
})

test('an update that pnpm ended over build scripts says the packages are in and what to run', { options: { sdk_panel: true } }, async ($, on) => {
  const seen = standIns(on)
  const output = 'Error: ERR_PNPM_IGNORED_BUILDS\n\n  Ignored build scripts: core-js-pure@3.52.0\n'
  const said = /^The packages are installed, but pnpm skipped the build scripts of core-js-pure@3\.52\.0/
  seen.reset({ run: { commandId: 'update-aiux', line: 'x', output, exitCode: 1, isRunning: false }, aiux: AIUX_PROJECT })
  const ui = await $.ui.mount({ ...PANE, surface: 'desktop' })
  expect(await ui.find({ type: 'Text', text: said })).toBeTruthy()
  await ui.unmount()

  // The same words in the output of a run that went well are not a failure.
  seen.reset({ run: { commandId: 'update-aiux', line: 'x', output, exitCode: 0, isRunning: false }, aiux: AIUX_PROJECT })
  const fine = await $.ui.mount({ ...PANE, surface: 'desktop' })
  expect(await fine.find({ type: 'Text', text: said })).toBeFalsy()
  await fine.unmount()
})

test('Update AIUX names the other packages pnpm takes along; npm takes none', { options: { sdk_panel: true } }, async ($, on) => {
  const seen = standIns(on)
  const question = async (manager: string, followsLatest: string[]) => {
    seen.reset({ latest: { AIUX: '23.0.0' }, aiux: { ...AIUX_PROJECT, manager, followsLatest } })
    seen.reply = 'Cancel'
    const ui = await $.ui.mount({ ...PANE, surface: 'desktop' })
    await ui.press({ key: 'update-aiux' })
    await ui.unmount()
    return seen.asked[seen.asked.length - 1]!.question
  }
  expect(await question('pnpm', AIUX_PROJECT.followsLatest)).toContain(
    'It can also update these, which package.json sets to latest: @servicenow/agent-pack-aiux, typescript.',
  )
  expect(await question('pnpm', [])).not.toContain('It can also update')
  expect(await question('npm', AIUX_PROJECT.followsLatest)).not.toContain('It can also update')
  expect(seen.ran).toEqual([])
})
