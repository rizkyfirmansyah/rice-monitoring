import React from 'react';
import { Link, NavLink, useNavigate } from 'react-router-dom';
import {
  BookOpen,
  ExternalLink,
  LogOut,
  Sprout,
  Server,
  Shield,
  UserRound,
  Users,
} from 'lucide-react';
import { Button } from '@/components/ui/button';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';
import { useRole } from '@/context/RoleContext';
import { logout } from '@/utils/auth';
import { API_BASE_URL } from '@/components/ConfigManager/utils';
import { cn } from '@/lib/utils';

const ROLE_OPTIONS = [
  { id: 'analyst', label: 'Analyst', icon: UserRound },
  { id: 'administrator', label: 'System Admin', icon: Shield },
];

const ADMIN_LINKS = [
  { to: '/roles', label: 'Role Management', icon: Users, end: true },
];

const Navbar = () => {
  const navigate = useNavigate();
  const { role, isAdmin, username } = useRole();

  const geoserverWebUrl =
    import.meta.env.VITE_GEOSERVER_URL ||
    `${window.location.protocol}//${window.location.hostname}:8080/geoserver`;
  const apiBase = String(API_BASE_URL || window.location.origin).replace(/\/$/, '');
  const swaggerDocsUrl = `${apiBase}/docs`;
  const redocDocsUrl = `${apiBase}/redoc`;

  const handleLogout = () => {
    logout();
    navigate('/', { replace: true });
  };

  return (
    <header className="sticky top-0 z-50 border-b border-slate-200 bg-white text-slate-800">
      <nav className="mx-auto flex max-w-7xl items-center justify-between gap-4 px-4 py-3 sm:px-6">
        <Link to="/config" className="flex min-w-0 items-center gap-3 no-underline">
          <span className="flex h-10 w-10 items-center justify-center rounded-lg bg-blue-50 text-blue-600">
            <Sprout className="h-5 w-5" aria-hidden />
          </span>
          <span className="min-w-0">
            <span className="block truncate text-base font-semibold leading-none text-slate-900">
              Rice Monitoring System
            </span>
            <span className="mt-1 block truncate text-xs text-slate-500">
              Paddy Rice Extent & Phenology Monitoring & Data Dissemination
            </span>
          </span>
        </Link>

        <div className="flex items-center gap-2 sm:gap-3">
          <div
            className="flex items-center gap-1 rounded-lg border border-slate-200 bg-slate-50 p-1"
            role="status"
            aria-label={`Active role: ${role === 'administrator' ? 'System Admin' : 'Analyst'}`}
          >
            <span className="hidden px-2 text-[11px] font-semibold uppercase tracking-wide text-slate-500 sm:inline">
              Active Role
            </span>
            {ROLE_OPTIONS.map((opt) => {
              const Icon = opt.icon;
              const active = role === opt.id;
              return (
                <span
                  key={opt.id}
                  className={cn(
                    'inline-flex h-8 items-center gap-1.5 rounded-md px-2.5 text-xs font-medium',
                    active
                      ? 'bg-blue-600 text-white shadow-sm ring-2 ring-blue-600/30 ring-offset-1'
                      : 'text-slate-400',
                  )}
                  aria-current={active ? 'true' : undefined}
                >
                  <Icon className="h-3.5 w-3.5" aria-hidden />
                  <span className={cn(!active && 'hidden sm:inline')}>{opt.label}</span>
                </span>
              );
            })}
          </div>

          {isAdmin ? (
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  className="hidden h-8 border-slate-200 text-xs text-slate-700 sm:inline-flex"
                >
                  Admin Tools
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end" className="w-56">
                <DropdownMenuLabel className="text-xs text-slate-500">
                  System Admin Quick Links
                </DropdownMenuLabel>
                <DropdownMenuSeparator />
                {ADMIN_LINKS.map((link) => {
                  const Icon = link.icon;
                  return (
                    <DropdownMenuItem key={link.to} asChild>
                      <Link to={link.to} className="cursor-pointer">
                        <Icon className="h-4 w-4" />
                        {link.label}
                      </Link>
                    </DropdownMenuItem>
                  );
                })}
                <DropdownMenuSeparator />
                <DropdownMenuItem asChild>
                  <a href={swaggerDocsUrl} target="_blank" rel="noopener noreferrer">
                    <BookOpen className="h-4 w-4" />
                    API Docs (Swagger)
                    <ExternalLink className="ml-auto h-3.5 w-3.5 opacity-60" />
                  </a>
                </DropdownMenuItem>
                <DropdownMenuItem asChild>
                  <a href={redocDocsUrl} target="_blank" rel="noopener noreferrer">
                    <BookOpen className="h-4 w-4" />
                    API Docs (ReDoc)
                    <ExternalLink className="ml-auto h-3.5 w-3.5 opacity-60" />
                  </a>
                </DropdownMenuItem>
                <DropdownMenuItem asChild>
                  <a href={geoserverWebUrl} target="_blank" rel="noopener noreferrer">
                    <Server className="h-4 w-4" />
                    GeoServer Console
                    <ExternalLink className="ml-auto h-3.5 w-3.5 opacity-60" />
                  </a>
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
          ) : null}

          {username ? (
            <span className="hidden text-xs text-slate-500 md:inline">{username}</span>
          ) : null}

          <Button
            type="button"
            variant="outline"
            size="sm"
            className="h-8 border-slate-200 text-xs text-slate-700"
            onClick={handleLogout}
          >
            <LogOut className="h-3.5 w-3.5" />
            Logout
          </Button>
        </div>
      </nav>

      {isAdmin ? (
        <div className="border-t border-slate-100 bg-slate-50">
          <div className="mx-auto flex max-w-7xl flex-wrap items-center gap-x-4 gap-y-1 px-4 py-2 text-xs sm:px-6">
            <span className="font-semibold uppercase tracking-wide text-slate-500">Admin</span>
            {ADMIN_LINKS.map((link) => (
              <NavLink
                key={link.to}
                to={link.to}
                end={link.end}
                className={({ isActive }) =>
                  cn(
                    'transition-colors hover:underline',
                    isActive ? 'font-semibold text-blue-700' : 'text-blue-600',
                  )
                }
              >
                {link.label}
              </NavLink>
            ))}
            <a
              href={swaggerDocsUrl}
              target="_blank"
              rel="noopener noreferrer"
              className="text-blue-600 hover:underline"
            >
              API Docs (Swagger)
            </a>
            <a
              href={redocDocsUrl}
              target="_blank"
              rel="noopener noreferrer"
              className="text-blue-600 hover:underline"
            >
              API Docs (ReDoc)
            </a>
            <a
              href={geoserverWebUrl}
              target="_blank"
              rel="noopener noreferrer"
              className="text-blue-600 hover:underline"
            >
              GeoServer Console
            </a>
          </div>
        </div>
      ) : null}
    </header>
  );
};

export default Navbar;
