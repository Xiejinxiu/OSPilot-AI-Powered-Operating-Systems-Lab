import { useEffect, useMemo, useRef, useState } from "react";

import "./console.css";
import {
  AppealsPage,
  ConfigPage,
  CoursesPage,
  DashboardPage,
  ExperimentEditPage,
  ExperimentListPage,
  ExperimentNewPage,
  ExportsPage,
  GradesPage,
  NodesPage,
  ProfilesPage,
  QuestionBatchPage,
  QuestionEditPage,
  QuestionListPage,
  QuestionNewPage,
  SubmissionsPage,
  UsersPage,
} from "./ConsolePages";
import { Icon, type IconName } from "./ConsoleUI";
import ChangePasswordDialog from "./ChangePasswordDialog";

export type ConsoleUser = {
  id: string;
  username: string;
  displayName: string;
  roles: string[];
  mustChangePassword?: boolean;
};

type PageKey =
  | "dashboard"
  | "users"
  | "courses"
  | "config"
  | "profiles"
  | "nodes"
  | "questions"
  | "question-new"
  | "question-batch"
  | "question-edit"
  | "experiments"
  | "experiment-new"
  | "experiment-edit"
  | "submissions"
  | "appeals"
  | "grades"
  | "exports";

type ConsoleRoute = { page: PageKey; id?: string; path: string };

type MenuItem = { page: PageKey; path: string; label: string; adminOnly?: boolean };
type MenuGroup = {
  key: string;
  title: string;
  icon: IconName;
  adminOnly?: boolean;
  items: MenuItem[];
};

const ADMIN_PAGES = new Set<PageKey>(["users", "config", "profiles", "nodes"]);

const MENU_GROUPS: MenuGroup[] = [
  {
    key: "general",
    title: "常用设置",
    icon: "settings",
    items: [
      { page: "users", path: "/admin/users", label: "用户管理", adminOnly: true },
      { page: "courses", path: "/admin/courses", label: "课程管理" },
      { page: "config", path: "/admin/config", label: "系统配置", adminOnly: true },
      { page: "profiles", path: "/admin/profiles", label: "环境档案", adminOnly: true },
      { page: "nodes", path: "/admin/nodes", label: "判题服务器", adminOnly: true },
    ],
  },
  {
    key: "questions",
    title: "题库",
    icon: "book",
    items: [
      { page: "questions", path: "/admin/questions", label: "题目列表" },
      { page: "question-new", path: "/admin/questions/new", label: "增加题目" },
      { page: "question-batch", path: "/admin/questions/batch", label: "导入导出题目" },
    ],
  },
  {
    key: "experiments",
    title: "实验",
    icon: "flask",
    items: [
      { page: "experiments", path: "/admin/experiments", label: "实验列表" },
      { page: "experiment-new", path: "/admin/experiments/new", label: "创建实验" },
    ],
  },
  {
    key: "teaching",
    title: "教学",
    icon: "chart",
    items: [
      { page: "submissions", path: "/admin/submissions", label: "提交记录" },
      { page: "appeals", path: "/admin/appeals", label: "申诉管理" },
      { page: "grades", path: "/admin/grades", label: "成绩与调分" },
      { page: "exports", path: "/admin/exports", label: "导出" },
    ],
  },
];

const ROLE_TEXT: Record<string, string> = {
  student: "学生",
  teacher: "教师",
  admin: "管理员",
};

function parseRoute(pathname: string): ConsoleRoute {
  const clean = (pathname.replace(/\/+$/, "") || "/admin");
  if (!clean.startsWith("/admin")) return { page: "dashboard", path: "/admin" };
  const rest = clean.slice("/admin".length);
  switch (rest) {
    case "":
      return { page: "dashboard", path: "/admin" };
    case "/users":
      return { page: "users", path: "/admin/users" };
    case "/courses":
      return { page: "courses", path: "/admin/courses" };
    case "/config":
      return { page: "config", path: "/admin/config" };
    case "/profiles":
      return { page: "profiles", path: "/admin/profiles" };
    case "/nodes":
      return { page: "nodes", path: "/admin/nodes" };
    case "/questions":
      return { page: "questions", path: "/admin/questions" };
    case "/questions/new":
      return { page: "question-new", path: "/admin/questions/new" };
    case "/questions/batch":
      return { page: "question-batch", path: "/admin/questions/batch" };
    case "/experiments":
      return { page: "experiments", path: "/admin/experiments" };
    case "/experiments/new":
      return { page: "experiment-new", path: "/admin/experiments/new" };
    case "/submissions":
      return { page: "submissions", path: "/admin/submissions" };
    case "/appeals":
      return { page: "appeals", path: "/admin/appeals" };
    case "/grades":
      return { page: "grades", path: "/admin/grades" };
    case "/exports":
      return { page: "exports", path: "/admin/exports" };
    default: {
      const questionMatch = rest.match(/^\/questions\/([^/]+)\/edit$/);
      if (questionMatch) {
        return {
          page: "question-edit",
          id: decodeURIComponent(questionMatch[1]),
          path: `/admin/questions/${questionMatch[1]}/edit`,
        };
      }
      const experimentMatch = rest.match(/^\/experiments\/([^/]+)\/edit$/);
      if (experimentMatch) {
        return {
          page: "experiment-edit",
          id: decodeURIComponent(experimentMatch[1]),
          path: `/admin/experiments/${experimentMatch[1]}/edit`,
        };
      }
      return { page: "dashboard", path: "/admin" };
    }
  }
}

function activeMenuPage(page: PageKey): PageKey {
  if (page === "question-edit") return "questions";
  if (page === "experiment-edit") return "experiments";
  return page;
}

function activeGroupKey(page: PageKey): string {
  const active = activeMenuPage(page);
  const group = MENU_GROUPS.find((item) => item.items.some((entry) => entry.page === active));
  return group?.key ?? "";
}

export default function ConsoleApp({
  user,
  onLogout,
  onLogoutAll,
  onPasswordChanged,
}: {
  user: ConsoleUser;
  onLogout: () => void | Promise<void>;
  onLogoutAll?: () => void | Promise<void>;
  onPasswordChanged: () => void;
}) {
  const isAdmin = user.roles.includes("admin");
  const [pathname, setPathname] = useState(() =>
    window.location.pathname.startsWith("/admin") ? window.location.pathname : "/admin",
  );
  const [openGroups, setOpenGroups] = useState<Record<string, boolean>>(() => {
    const key = activeGroupKey(parseRoute(window.location.pathname).page);
    return key ? { [key]: true } : {};
  });
  const [userMenuOpen, setUserMenuOpen] = useState(false);
  const [passwordDialogOpen, setPasswordDialogOpen] = useState(false);
  const userMenuRef = useRef<HTMLDivElement | null>(null);

  const route = useMemo(() => parseRoute(pathname), [pathname]);

  const navigate = (path: string, replace = false) => {
    if (path === window.location.pathname) {
      setPathname(path);
      return;
    }
    if (replace) window.history.replaceState({}, "", path);
    else window.history.pushState({}, "", path);
    setPathname(path);
    setUserMenuOpen(false);
    window.scrollTo(0, 0);
  };

  useEffect(() => {
    if (!window.location.pathname.startsWith("/admin")) {
      window.history.replaceState({}, "", "/admin");
      setPathname("/admin");
    }
    const onPopState = () => setPathname(window.location.pathname);
    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
  }, []);

  useEffect(() => {
    if (!isAdmin && ADMIN_PAGES.has(route.page)) {
      navigate("/admin", true);
      return;
    }
    if (route.path !== pathname) {
      navigate(route.path, true);
    }
    const groupKey = activeGroupKey(route.page);
    if (groupKey) {
      setOpenGroups((previous) => (previous[groupKey] ? previous : { ...previous, [groupKey]: true }));
    }
  }, [route, pathname, isAdmin]);

  useEffect(() => {
    if (!userMenuOpen) return;
    const onClickOutside = (event: MouseEvent) => {
      if (userMenuRef.current && !userMenuRef.current.contains(event.target as Node)) {
        setUserMenuOpen(false);
      }
    };
    document.addEventListener("mousedown", onClickOutside);
    return () => document.removeEventListener("mousedown", onClickOutside);
  }, [userMenuOpen]);

  const activePage = activeMenuPage(route.page);
  const toggleFullscreen = () => {
    if (document.fullscreenElement) void document.exitFullscreen();
    else void document.documentElement.requestFullscreen?.();
  };

  const content = (() => {
    switch (route.page) {
      case "dashboard":
        return <DashboardPage user={user} isAdmin={isAdmin} navigate={navigate} />;
      case "users":
        return <UsersPage currentUserId={user.id} />;
      case "courses":
        return <CoursesPage isAdmin={isAdmin} />;
      case "config":
        return <ConfigPage />;
      case "profiles":
        return <ProfilesPage />;
      case "nodes":
        return <NodesPage />;
      case "question-edit":
        return <QuestionEditPage id={route.id ?? ""} navigate={navigate} />;
      case "questions":
        return <QuestionListPage navigate={navigate} />;
      case "question-new":
        return <QuestionNewPage navigate={navigate} />;
      case "question-batch":
        return <QuestionBatchPage navigate={navigate} />;
      case "experiments":
        return <ExperimentListPage navigate={navigate} />;
      case "experiment-new":
        return <ExperimentNewPage navigate={navigate} />;
      case "experiment-edit":
        return <ExperimentEditPage id={route.id ?? ""} navigate={navigate} />;
      case "submissions":
        return <SubmissionsPage />;
      case "appeals":
        return <AppealsPage />;
      case "grades":
        return <GradesPage />;
      case "exports":
        return <ExportsPage />;
      default:
        return <DashboardPage user={user} isAdmin={isAdmin} navigate={navigate} />;
    }
  })();

  return (
    <div className="adm-root">
      <aside className="adm-sidebar">
        <div className="adm-sidebar-logo">
          <div className="adm-logo-badge">OS</div>
          <div className="adm-logo-name">OSPilot</div>
        </div>
        <nav className="adm-menu" aria-label="后台导航">
          <button
            type="button"
            className={`adm-menu-item${activePage === "dashboard" ? " active" : ""}`}
            onClick={() => navigate("/admin")}
          >
            <Icon name="dashboard" size={16} />
            仪表盘
          </button>
          {MENU_GROUPS.filter((group) => !group.adminOnly || isAdmin).map((group) => (
            <div key={group.key}>
              <button
                type="button"
                className="adm-menu-group-title"
                onClick={() =>
                  setOpenGroups((previous) => ({ ...previous, [group.key]: !previous[group.key] }))
                }
                aria-expanded={Boolean(openGroups[group.key])}
              >
                <Icon name={group.icon} size={16} />
                {group.title}
                <Icon
                  name="chevron"
                  size={14}
                  className={`adm-menu-caret${openGroups[group.key] ? " open" : ""}`}
                />
              </button>
              {openGroups[group.key] &&
                group.items
                  .filter((item) => !item.adminOnly || isAdmin)
                  .map((item) => (
                    <button
                      type="button"
                      key={item.path}
                      className={`adm-menu-item sub${activePage === item.page ? " active" : ""}`}
                      onClick={() => navigate(item.path)}
                    >
                      {item.label}
                    </button>
                  ))}
            </div>
          ))}
        </nav>
      </aside>

      <header className="adm-header">
        <button type="button" className="adm-header-button" title="全屏" onClick={toggleFullscreen}>
          <Icon name="fullscreen" size={16} />
        </button>
        <div className="adm-user-menu" ref={userMenuRef}>
          <button
            type="button"
            className="adm-user-button"
            onClick={() => setUserMenuOpen((value) => !value)}
            title={`${user.displayName}（${user.username}）`}
          >
            {user.displayName || user.username}
            <Icon name="chevron" size={13} />
          </button>
          {userMenuOpen && (
            <div className="adm-user-dropdown">
              <div style={{ padding: "8px 16px 4px", color: "#909399", fontSize: 12 }}>
                {user.roles.map((role) => ROLE_TEXT[role] ?? role).join(" / ")}
              </div>
              <button
                type="button"
                onClick={() => {
                  setUserMenuOpen(false);
                  setPasswordDialogOpen(true);
                }}
              >
                <Icon name="settings" size={14} />
                修改密码
              </button>
              <button type="button" onClick={() => void onLogout()}>
                <Icon name="logout" size={14} />
                退出当前会话
              </button>
              {onLogoutAll && (
                <button type="button" onClick={() => void onLogoutAll()}>
                  <Icon name="logout" size={14} />
                  退出所有设备
                </button>
              )}
            </div>
          )}
        </div>
      </header>

      <main className="adm-content">
        <div className="adm-content-inner">{content}</div>
        <div className="adm-footer">Build Version: 1.5.2</div>
      </main>
      <ChangePasswordDialog
        open={passwordDialogOpen}
        onClose={() => setPasswordDialogOpen(false)}
        onChanged={onPasswordChanged}
      />
    </div>
  );
}
