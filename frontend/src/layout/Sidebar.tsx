import { NavLink, useLocation } from 'react-router-dom'
import { motion } from 'framer-motion'
import {
  LayoutDashboard, Scissors, Library, BarChart2,
  Settings, Music2, Github
} from 'lucide-react'

const NAV = [
  { to: '/',           icon: LayoutDashboard, label: 'Dashboard' },
  { to: '/separator',  icon: Scissors,         label: 'Separator'  },
  { to: '/library',    icon: Library,          label: 'Library'    },
  { to: '/analysis',   icon: BarChart2,        label: 'Analysis'   },
  { to: '/settings',   icon: Settings,         label: 'Settings'   },
]

export function Sidebar() {
  const { pathname } = useLocation()

  return (
    <aside className="fixed left-0 top-0 h-screen w-56 flex flex-col border-r border-white/6 bg-[#0b0b12]/90 backdrop-blur-xl z-40">
      {/* Logo */}
      <div className="flex items-center gap-3 px-5 h-16 border-b border-white/6 shrink-0">
        <div className="w-8 h-8 rounded-xl bg-gradient-to-br from-indigo-500 to-violet-600 flex items-center justify-center shadow-lg shadow-indigo-500/30">
          <Music2 size={16} className="text-white" />
        </div>
        <div>
          <span className="font-bold text-white text-sm tracking-wide">StemSplit</span>
          <span className="ml-2 text-[10px] px-1.5 py-0.5 rounded-full bg-indigo-500/20 text-indigo-400 font-medium">beta</span>
        </div>
      </div>

      {/* Nav */}
      <nav className="flex-1 px-3 py-4 space-y-0.5 overflow-y-auto">
        {NAV.map(({ to, icon: Icon, label }) => {
          const active = to === '/' ? pathname === '/' : pathname.startsWith(to)
          return (
            <NavLink key={to} to={to} className="block relative group">
              {active && (
                <motion.div
                  layoutId="sidebar-pill"
                  className="absolute inset-0 rounded-xl bg-indigo-500/12 border border-indigo-500/20"
                  transition={{ type: 'spring', stiffness: 400, damping: 35 }}
                />
              )}
              <div className={`relative flex items-center gap-3 px-3 py-2.5 rounded-xl transition-colors ${
                active ? 'text-indigo-300' : 'text-white/40 hover:text-white/70'
              }`}>
                <Icon size={17} strokeWidth={active ? 2.2 : 1.8} />
                <span className="text-sm font-medium">{label}</span>
              </div>
            </NavLink>
          )
        })}
      </nav>

      {/* Footer */}
      <div className="px-5 py-4 border-t border-white/6 shrink-0">
        <a
          href="https://github.com/facebookresearch/demucs"
          target="_blank"
          rel="noreferrer"
          className="flex items-center gap-2 text-white/25 hover:text-white/50 transition-colors text-xs"
        >
          <Github size={13} />
          Powered by Demucs
        </a>
      </div>
    </aside>
  )
}
