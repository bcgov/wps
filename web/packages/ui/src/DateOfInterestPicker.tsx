import { PlayArrow } from '@mui/icons-material'
import { CircularProgress, IconButton, TextField, type TextFieldProps } from '@mui/material'
import {
  CalendarIcon,
  DatePicker,
  type DatePickerFieldProps,
  type DatePickerProps,
  LocalizationProvider,
  usePickerContext,
  useSplitFieldProps
} from '@mui/x-date-pickers'
import { AdapterLuxon } from '@mui/x-date-pickers/AdapterLuxon'
import { isNil, isNull } from 'lodash'
import type { DateTime } from 'luxon'
import React from 'react'

// at 18px the arrow glyph is 8.25 x 10.5 and the calendar glyph is 13.5 x 15
const SMALL_ICON_SIZE = '18px'
const SMALL_FONT_SIZE = '14px'

const ARROW_BUTTON_SX = { paddingLeft: 0 }
// negative margins offset the input's 14px side padding so the outer icons sit near the border
const SMALL_BACK_BUTTON_SX = { padding: '4px', marginLeft: '-9px' }
const SMALL_FORWARD_BUTTON_SX = { padding: '4px', marginRight: '6px' }
const SMALL_CALENDAR_BUTTON_SX = { padding: '4px', marginRight: '-9px' }

type FieldSlotProps = { input?: NonNullable<TextFieldProps['slotProps']>['input'] }

interface CustomDateTextFieldProps extends DatePickerFieldProps {
  date: DateTime | null
  updateDate: React.Dispatch<React.SetStateAction<DateTime>>
  minimumDate: DateTime
  maximumDate: DateTime
  /** Theme palette path or CSS color for the border, calendar icon and arrow buttons. */
  accentColor?: string
  size?: TextFieldProps['size']
  sx?: TextFieldProps['sx']
  slotProps?: FieldSlotProps
}

function CustomDateTextField(props: Readonly<CustomDateTextFieldProps>) {
  const { forwardedProps } = useSplitFieldProps(props, 'date')
  const {
    date,
    updateDate,
    minimumDate,
    maximumDate,
    accentColor,
    size,
    sx,
    slotProps: externalSlotProps,
    ...other
  } = forwardedProps
  const pickerContext = usePickerContext<DateTime | null>()
  const disabled = pickerContext.disabled
  const isSmall = size === 'small'
  const iconSx = isSmall ? { fontSize: SMALL_ICON_SIZE } : undefined

  // disabled and focused states keep their default colors
  const accentSx = accentColor
    ? {
        '& .MuiOutlinedInput-notchedOutline': { borderColor: accentColor },
        '& .MuiOutlinedInput-root:hover:not(.Mui-disabled):not(.Mui-focused) .MuiOutlinedInput-notchedOutline': {
          borderColor: accentColor
        },
        '& .MuiIconButton-root:not(.Mui-disabled)': { color: accentColor }
      }
    : {}

  const handleTogglePicker = () => {
    pickerContext.setOpen(prev => !prev)
  }

  const handleArrowButton = (value: number) => {
    if (!isNil(date)) {
      const newDate = date.plus({ days: value })
      updateDate(newDate)
    }
  }

  const renderStartAdornments = () => {
    return (
      <>
        <IconButton
          disabled={disabled || isNil(date) || minimumDate >= date.minus({ days: 1 })}
          onClick={() => handleArrowButton(-1)}
          sx={{ ...(isSmall ? SMALL_BACK_BUTTON_SX : ARROW_BUTTON_SX), transform: 'rotate(180deg)' }}
        >
          <PlayArrow sx={iconSx} />
        </IconButton>
        <IconButton
          disabled={disabled || isNil(date) || date >= maximumDate}
          onClick={() => handleArrowButton(1)}
          sx={isSmall ? SMALL_FORWARD_BUTTON_SX : ARROW_BUTTON_SX}
        >
          <PlayArrow sx={iconSx} />
        </IconButton>
      </>
    )
  }

  const renderEndAdornments = () => {
    return (
      <IconButton
        aria-label="calendar"
        onClick={handleTogglePicker}
        disabled={disabled}
        sx={isSmall ? SMALL_CALENDAR_BUTTON_SX : undefined}
      >
        <CalendarIcon sx={iconSx} />
      </IconButton>
    )
  }

  return (
    <TextField
      {...other}
      size={size}
      sx={[accentSx, ...(Array.isArray(sx) ? sx : [sx])]}
      disabled={disabled}
      label={pickerContext.label}
      value={
        isNil(pickerContext.value)
          ? 'No data available'
          : pickerContext.value.toLocaleString({ weekday: 'short', month: 'short', day: 'numeric', year: 'numeric' })
      }
      slotProps={{
        input: {
          ...externalSlotProps?.input,
          ref: pickerContext.triggerRef,
          readOnly: true,
          startAdornment: renderStartAdornments(),
          endAdornment: renderEndAdornments(),
          sx: {
            cursor: disabled ? 'default' : 'pointer',
            '& *': { cursor: 'inherit' },
            // set on the input only, as the label's gap in the border is sized from the root font size
            ...(isSmall && { '& .MuiInputBase-input': { fontSize: SMALL_FONT_SIZE } }),
            ...(externalSlotProps?.input as { sx?: object })?.sx
          }
        }
      }}
    />
  )
}

interface DateOfInterestPickerProps extends Omit<DatePickerProps, 'slotProps'> {
  slotProps?: DatePickerProps['slotProps'] & FieldSlotProps
  date: DateTime | null
  updateDate: (d: DateTime) => void
  currentYearMinDate?: DateTime
  currentYearMaxDate?: DateTime
  historicalMinDate?: DateTime
  historicalMaxDate?: DateTime
  /** Theme palette path or CSS color for the border, calendar icon and arrow buttons. */
  accentColor?: string
  /** Size of the text field; 'small' also shrinks the date text and the arrow and calendar icons. */
  size?: TextFieldProps['size']
}

const DateOfInterestPicker = ({
  date,
  currentYearMinDate,
  currentYearMaxDate,
  historicalMinDate,
  historicalMaxDate,
  updateDate,
  accentColor,
  size,
  disabled,
  ...other
}: DateOfInterestPickerProps) => {
  return (
    <LocalizationProvider dateAdapter={AdapterLuxon}>
      <DatePicker
        loading={isNil(date)}
        renderLoading={() => <CircularProgress />}
        label={other.label ?? 'Date of Interest'}
        format="yyyy/MM/dd"
        maxDate={historicalMaxDate}
        minDate={historicalMinDate}
        disabled={disabled}
        onAccept={(newValue: DateTime | null) => {
          if (!isNull(newValue) && newValue.isValid) {
            updateDate(newValue)
          }
        }}
        slots={{ ...other.slots, field: CustomDateTextField }}
        slotProps={{
          ...other.slotProps,
          actionBar: { actions: ['today'] },
          field: {
            date,
            updateDate,
            minimumDate: currentYearMinDate,
            maximumDate: currentYearMaxDate,
            accentColor,
            size,
            sx: other.sx,
            slotProps: other.slotProps
          } as any
        }}
        value={date}
      />
    </LocalizationProvider>
  )
}
export default React.memo(DateOfInterestPicker)
