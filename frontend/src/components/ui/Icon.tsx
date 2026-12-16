import type { ReactNode, SVGProps } from 'react'

export type IconName =
  | 'search'
  | 'plus'
  | 'paperclip'
  | 'image'
  | 'newChat'
  | 'trash'
  | 'pencil'
  | 'copy'
  | 'download'
  | 'printer'
  | 'pin'
  | 'sort'
  | 'close'
  | 'ellipsis'
  | 'save'
  | 'check'
  | 'chevronDown'
  | 'arrowDown'

const paths: Record<IconName, ReactNode> = {
  search: (
    <>
      <circle cx="11" cy="11" r="7" />
      <path d="m20 20-3.5-3.5" />
    </>
  ),
  plus: <path d="M12 5v14M5 12h14" />,
  paperclip: (
    <path d="M21.44 11.05 12.1 20.4a5.5 5.5 0 1 1-7.78-7.78l10.6-10.6a3.5 3.5 0 1 1 4.95 4.95L8.7 17.55a1.5 1.5 0 1 1-2.12-2.12l8.49-8.49" />
  ),
  image: (
    <>
      <rect x="3" y="5" width="18" height="14" rx="2" />
      <circle cx="8.5" cy="10" r="1.5" />
      <path d="m21 15-5-5-9 9" />
    </>
  ),
  newChat: (
    <>
      <path d="M12 5v6M9 8h6" />
      <path d="M21 15a4 4 0 0 1-4 4H8l-5 3V7a4 4 0 0 1 4-4h6" />
    </>
  ),
  trash: (
    <>
      <path d="M4 7h16" />
      <path d="M10 11v6M14 11v6" />
      <path d="M6 7l1 14h10l1-14" />
      <path d="M9 7V4h6v3" />
    </>
  ),
  pencil: (
    <path d="M12 20h9M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z" />
  ),
  copy: (
    <>
      <rect x="9" y="9" width="11" height="11" rx="2" />
      <path d="M5 15V5h10" />
    </>
  ),
  download: (
    <>
      <path d="M12 4v12" />
      <path d="m7 11 5 5 5-5" />
      <path d="M5 20h14" />
    </>
  ),
  printer: (
    <>
      <path d="M6 9V3h12v6" />
      <rect x="4" y="9" width="16" height="8" rx="2" />
      <path d="M6 17h12v4H6z" />
    </>
  ),
  pin: (
    <path d="M12 17v5M8 3h8l-1 7a4 4 0 1 1-6 0Z" />
  ),
  sort: (
    <>
      <path d="m7 7-3 3 3 3" />
      <path d="M4 10h10" />
      <path d="m17 17 3-3-3-3" />
      <path d="M20 14H10" />
    </>
  ),
  close: <path d="M6 6l12 12M18 6 6 18" />,
  ellipsis: (
    <>
      <circle cx="6" cy="12" r="1.4" />
      <circle cx="12" cy="12" r="1.4" />
      <circle cx="18" cy="12" r="1.4" />
    </>
  ),
  save: (
    <>
      <path d="M5 4h11l3 3v13H5V4z" />
      <path d="M8 4v5h8V4" />
      <path d="M8 16h8v4H8z" />
    </>
  ),
  check: <path d="m5 12 5 5 9-9" />,
  chevronDown: <path d="m6 9 6 6 6-6" />,
  arrowDown: (
    <>
      <path d="M12 5v14" />
      <path d="m6 13 6 6 6-6" />
    </>
  ),
}

type Props = SVGProps<SVGSVGElement> & {
  name: IconName
}

export function Icon({ name, className, ...props }: Props) {
  return (
    <svg
      viewBox="0 0 24 24"
      width="1.1em"
      height="1.1em"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      className={className}
      {...props}
    >
      {paths[name]}
    </svg>
  )
}
