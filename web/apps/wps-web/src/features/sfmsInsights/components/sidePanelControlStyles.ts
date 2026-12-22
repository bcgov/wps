/* Shared styling for controls in the side panel. */

export const CONTROL_FONT_SIZE = '14px'
export const CONTROL_HEIGHT = 34

// the controls below the date picker in DateTimeSourceSection leave this space on the right so they line up with the picker, not the info button
export const CONTROL_GAP = 6
export const INFO_BUTTON_WIDTH = 32
export const PICKER_ALIGNMENT_MARGIN = `${CONTROL_GAP + INFO_BUTTON_WIDTH}px`

export const SECTION_HEADER_BACKGROUND = '#ebeef7'

export const SUBHEADING_SX = { fontSize: CONTROL_FONT_SIZE, fontWeight: 'bold' } as const

export const CONTROL_LABEL_SX = {
  fontSize: '0.75rem',
  color: '#43597A',
  lineHeight: 1.3,
  mb: '2px',
  whiteSpace: 'nowrap'
} as const

export const CONTROL_SELECT_SX = {
  height: CONTROL_HEIGHT,
  width: '100%',
  '& .MuiSelect-select': { fontSize: CONTROL_FONT_SIZE, lineHeight: '1.4375em', paddingLeft: '10px' },
  // extra classes are needed to override MUI's own right padding
  '& .MuiSelect-select.MuiInputBase-input.MuiOutlinedInput-input': { paddingRight: '24px' },
  '& .MuiSelect-icon': { right: '2px' },
  '& .MuiOutlinedInput-notchedOutline, &:hover:not(.Mui-disabled) .MuiOutlinedInput-notchedOutline': {
    borderColor: 'primary.main'
  },
  '& .MuiSelect-icon:not(.Mui-disabled)': { color: 'primary.main' },
  '&.Mui-disabled': { backgroundColor: '#ebeef3' }
}
