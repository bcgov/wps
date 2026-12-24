import { fireEvent, render, screen } from '@testing-library/react'
import { RunType } from '@wps/api/runType'
import { DateTime } from 'luxon'
import type { ComponentProps } from 'react'
import { Granularity } from '@/features/sfmsInsights/granularity'
import DateTimeSourceSection from './DateTimeSourceSection'

const { PICKED_DATE } = vi.hoisted(() => ({ PICKED_DATE: '2025-12-15' }))

vi.mock('@wps/ui/DateOfInterestPicker', () => ({
  default: ({ date, updateDate }: { date: DateTime | null; updateDate: (date: DateTime) => void }) => (
    <button type="button" data-testid="date-picker" onClick={() => updateDate(DateTime.fromISO(PICKED_DATE))}>
      {date?.toISODate()}
    </button>
  )
}))



describe('DateTimeSourceSection', () => {
  const INITIAL_DATE = DateTime.fromISO('2025-11-02')
  const setDate = vi.fn()
  const setGranularity = vi.fn()
  const setHour = vi.fn()
  const setRunType = vi.fn()

  const renderSection = (props: Partial<ComponentProps<typeof DateTimeSourceSection>> = {}) =>
    render(
      <DateTimeSourceSection
        isLoading={false}
        date={INITIAL_DATE}
        setDate={setDate}
        minDate={DateTime.fromISO('2025-01-01')}
        maxDate={DateTime.fromISO('2025-12-31')}
        granularity={Granularity.DAILY}
        setGranularity={setGranularity}
        hour={null}
        setHour={setHour}
        runType={RunType.ACTUAL}
        setRunType={setRunType}
        {...props}
      />
    )

  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('should show a spinner instead of the date picker while loading', () => {
    renderSection({ isLoading: true })
    expect(screen.getByRole('progressbar')).toBeInTheDocument()
    expect(screen.queryByTestId('date-picker')).not.toBeInTheDocument()
  })

  it('should show the date and call setDate when it changes', () => {
    renderSection()
    const mockedPicker = screen.getByTestId('date-picker')
    expect(mockedPicker).toHaveTextContent(INITIAL_DATE.toISODate()!)
    fireEvent.click(mockedPicker)
    expect(setDate).toHaveBeenCalledTimes(1)
    expect(setDate.mock.calls[0][0].toISODate()).toBe(PICKED_DATE)
  })

  it('should only call setGranularity when a different granularity is clicked', () => {
    renderSection()
    fireEvent.click(screen.getByRole('button', { name: 'Day' }))
    expect(setGranularity).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Hour' }))
    expect(setGranularity).toHaveBeenCalledTimes(1)
    expect(setGranularity).toHaveBeenCalledWith(Granularity.HOURLY)
  })

  it('should disable the hour dropdown for daily granularity', () => {
    renderSection()
    expect(screen.getByRole('combobox', { name: /Hour/ })).toHaveAttribute('aria-disabled', 'true')
  })

  it('should call setHour when an hour is selected', () => {
    renderSection({ granularity: Granularity.HOURLY })
    fireEvent.mouseDown(screen.getByRole('combobox', { name: /Hour/ }))
    fireEvent.click(screen.getByRole('option', { name: '13:00' }))
    expect(setHour).toHaveBeenCalledWith(13)
  })

  it('should call setRunType when a source is selected', () => {
    renderSection()
    fireEvent.mouseDown(screen.getByRole('combobox', { name: 'Source' }))
    fireEvent.click(screen.getByRole('option', { name: 'Forecast' }))
    expect(setRunType).toHaveBeenCalledWith(RunType.FORECAST)
  })
})
