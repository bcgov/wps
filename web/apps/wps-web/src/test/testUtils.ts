import { configureStore, type Reducer } from '@reduxjs/toolkit'
import rootReducer, { type RootState } from '@/app/rootReducer'

export const createTestStore = <S = RootState>(initialState?: S, reducer: Reducer<S> = rootReducer as Reducer<S>) => {
  return configureStore({
    reducer,
    preloadedState: initialState,
    middleware: getDefaultMiddleware =>
      getDefaultMiddleware({
        immutableCheck: false,
        serializableCheck: false
      })
  })
}

export const createLayerMock = (name: string) => {
  const mockSource = {
    on: vi.fn(),
    un: vi.fn(),
    once: vi.fn()
  }
  return {
    set: vi.fn(),
    setStyle: vi.fn(),
    changed: vi.fn(),
    getProperties: vi.fn(() => ({ name })),
    setVisible: vi.fn(),
    setSource: vi.fn(),
    getSource: vi.fn(() => mockSource),
    getZIndex: vi.fn(() => 52),
    getMinZoom: vi.fn(() => 0),
    on: vi.fn(),
    un: vi.fn(),
    once: vi.fn(),
    addEventListener: vi.fn(),
    removeEventListener: vi.fn()
  }
}

// Evaluates the max-width queries from theme.breakpoints.down against the given screen width.
// Call vi.unstubAllGlobals() after each test that uses it.
export const mockScreenWidth = (width: number) => {
  vi.stubGlobal('matchMedia', (query: string) => ({
    matches: width <= Number(/max-width:\s*([\d.]+)px/.exec(query)?.[1]),
    media: query,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
    addListener: vi.fn(),
    removeListener: vi.fn()
  }))
}
