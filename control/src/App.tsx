import React, { useState, useEffect, useCallback } from 'react';
import { useTranslation } from 'react-i18next';
import { useDatabaseSession } from './context/DatabaseSessionContext';
import { JobBuilder } from './components/JobBuilder';
import { QueryTerminal } from './components/QueryTerminal';
import { DatabaseExplorer } from './components/DatabaseExplorer';
import { ConnectionPanel } from './components/ConnectionPanel';
import { CSVImport } from './components/CSVImport';

type ViewMode = 'etl' | 'query' | 'catalog' | 'connection' | 'csv_import';

interface QueryHistoryItem {
  id: string;
  title: string;
  sql: string;
}

// Custom hook to detect window size for responsive layouts
function useWindowSize() {
  const [size, setSize] = useState({
    width: window.innerWidth,
    height: window.innerHeight,
  });

  useEffect(() => {
    const handleResize = () => {
      setSize({ width: window.innerWidth, height: window.innerHeight });
    };
    window.addEventListener('resize', handleResize);
    return () => window.removeEventListener('resize', handleResize);
  }, []);

  return size;
}

interface TooltipProps {
  content: string;
  children: React.ReactNode;
  disabled: boolean;
}
const Tooltip: React.FC<TooltipProps> = ({ content, children, disabled }) => {
  const [visible, setVisible] = useState(false);
  if (disabled) return <>{children}</>;
  return (
    <div 
      style={{ position: 'relative', display: 'flex', width: '100%' }}
      onMouseEnter={() => setVisible(true)}
      onMouseLeave={() => setVisible(false)}
    >
      {children}
      {visible && (
        <div style={{
          position: 'absolute',
          left: '100%',
          top: '50%',
          transform: 'translateY(-50%)',
          marginLeft: '12px',
          backgroundColor: '#0F172A',
          color: '#FFFFFF',
          padding: '6px 10px',
          borderRadius: '6px',
          fontSize: '12px',
          fontWeight: 500,
          whiteSpace: 'nowrap',
          boxShadow: '0 4px 6px -1px rgba(0, 0, 0, 0.1)',
          zIndex: 9999,
          pointerEvents: 'none',
        }}>
          {content}
          <div style={{
            position: 'absolute',
            right: '100%',
            top: '50%',
            transform: 'translateY(-50%)',
            borderWidth: '5px',
            borderStyle: 'solid',
            borderColor: 'transparent #0F172A transparent transparent',
          }} />
        </div>
      )}
    </div>
  );
};

function App() {
  const { t } = useTranslation();
  const [isCollapsed, setIsCollapsed] = useState<boolean>(false);
  const [isIngestionExpanded, setIsIngestionExpanded] = useState<boolean>(false);
  const [isSidebarHovered, setIsSidebarHovered] = useState<boolean>(false);
  const [showHelp, setShowHelp] = useState<boolean>(false);
  
  // Resizable / scalable Sidebar width state (just like ChatGPT!)
  const [sidebarWidth, setSidebarWidth] = useState<number>(240);
  const [isResizing, setIsResizing] = useState<boolean>(false);

  // Drag-to-resize Sidebar handler
  const startResizing = useCallback((e: React.MouseEvent) => {
    e.preventDefault();
    setIsResizing(true);
  }, []);

  useEffect(() => {
    if (!isResizing) return;

    const handleMouseMove = (e: MouseEvent) => {
      // Symmetrically constraint width between 180px and 450px
      const newWidth = Math.max(180, Math.min(e.clientX, 450));
      setSidebarWidth(newWidth);
    };

    const handleMouseUp = () => {
      setIsResizing(false);
    };

    window.addEventListener('mousemove', handleMouseMove);
    window.addEventListener('mouseup', handleMouseUp);
    return () => {
      window.removeEventListener('mousemove', handleMouseMove);
      window.removeEventListener('mouseup', handleMouseUp);
    };
  }, [isResizing]);

  const {
    isWorkspaceAuthenticated,
    setWorkspaceToken,
    sessionToken,
    selectedNS,
    setSelectedNS,
    remoteNamespaces,
  } = useDatabaseSession();

  const [activeView, setActiveView] = useState<ViewMode>('catalog');

  // Query History States
  const [recentQueries, setRecentQueries] = useState<QueryHistoryItem[]>(() => {
    try {
      const saved = localStorage.getItem('excalake_query_history');
      return saved ? JSON.parse(saved) : [];
    } catch {
      return [];
    }
  });
  const [editingQueryId, setEditingQueryId] = useState<string | null>(null);
  const [editingQueryText, setEditingQueryText] = useState<string>('');
  const [hoveredQueryId, setHoveredQueryId] = useState<string | null>(null);

  // Persistent storage sync
  useEffect(() => {
    localStorage.setItem('excalake_query_history', JSON.stringify(recentQueries));
  }, [recentQueries]);

  // Handle dynamic query execution event listener to capture and append real queries
  useEffect(() => {
    const handleNewQueryRun = (e: Event) => {
      const customEvent = e as CustomEvent;
      const sqlText = customEvent.detail?.sql;
      if (!sqlText || !sqlText.trim()) return;
      
      // Auto-extract first line or first 24 characters as title
      let firstLine = sqlText.trim().split('\n')[0].replace(/--/g, '').trim();
      if (firstLine.length > 24) {
        firstLine = firstLine.substring(0, 24) + '...';
      }
      const title = firstLine || 'New Query';
      
      setRecentQueries((prev) => {
        const filtered = prev.filter((q) => q.sql !== sqlText);
        return [
          { id: 'q_' + Date.now(), title, sql: sqlText },
          ...filtered
        ].slice(0, 10); // Keep max 10 query history items
      });
    };
    window.addEventListener('excalake_query_run', handleNewQueryRun);
    return () => {
      window.removeEventListener('excalake_query_run', handleNewQueryRun);
    };
  }, []);

  const handleQueryHistoryClick = (item: QueryHistoryItem) => {
    localStorage.setItem('excalake_selected_query', item.sql);
    window.dispatchEvent(new Event('excalake_query_selected'));
    handleNavigate('query');
  };

  const handleRenameQuery = (id: string, newTitle: string) => {
    if (!newTitle.trim()) return;
    setRecentQueries((prev) => prev.map((q) => q.id === id ? { ...q, title: newTitle } : q));
    setEditingQueryId(null);
  };

  const handleDeleteQuery = (id: string) => {
    setRecentQueries((prev) => prev.filter((q) => q.id !== id));
  };

  // Inject keyframe once on mount inside App.tsx
  useEffect(() => {
    const styleId = 'excalake-spin-keyframes';
    if (!document.getElementById(styleId)) {
      const style = document.createElement('style');
      style.id = styleId;
      style.innerHTML = `
        html, body, #root {
          margin: 0;
          padding: 0;
          width: 100%;
          height: 100%;
          overflow: hidden;
          background-color: #F8FAFC;
          font-family: 'Google Sans', 'Inter', -apple-system, BlinkMacSystemFont, sans-serif;
        }
        
        /* Modern, minimal scrollbar stylings */
        ::-webkit-scrollbar {
          width: 6px;
          height: 6px;
        }
        
        .sidebar-resize-handle:hover {
          background-color: #2563EB !important;
          opacity: 0.6;
        }
        ::-webkit-scrollbar-track {
          background: transparent;
        }
        ::-webkit-scrollbar-thumb {
          background: #E2E8F0 !important;
          border-radius: 999px;
        }
        ::-webkit-scrollbar-thumb:hover {
          background: #CBD5E1 !important;
        }
        
        @keyframes df-spin {
          from { transform: rotate(0deg); }
          to { transform: rotate(360deg); }
        }
        .df-nav-btn {
          transition: background-color 150ms ease, color 150ms ease;
        }
        .df-nav-btn:hover {
          background-color: #F3F6FA !important;
        }
        .df-nav-btn-active:hover {
          background-color: #EEF4FF !important;
        }
        
        /* Sleek Gemini Light-Style Sidebar Button overrides */
        .df-sidebar-btn {
          color: #475569 !important;
          transition: background-color 150ms ease, color 150ms ease;
        }
        .df-sidebar-btn:hover {
          background-color: #E2E8F0 !important;
          color: #0F172A !important;
        }
        .df-sidebar-btn-active {
          background-color: #EEF4FF !important;
          color: #2563EB !important;
        }
        
        /* Sleek Gemini Light-Style Tree Nodes overrides */
        .df-tree-node {
          color: #475569 !important;
          transition: background-color 150ms ease, color 150ms ease;
        }
        .df-tree-node:hover {
          background-color: #E2E8F0 !important;
          color: #0F172A !important;
        }
        .df-tree-node-active {
          background-color: #EEF4FF !important;
          color: #2563EB !important;
        }
        
        /* Hover revealed context menu */
        .df-tree-node .df-node-menu {
          opacity: 0;
          transition: opacity 150ms ease;
        }
        .df-tree-node:hover .df-node-menu {
          opacity: 1;
        }
      `;
      document.head.appendChild(style);
    }
  }, []);

  // Layer 1 login state
  const [loginInput, setLoginInput] = useState('');
  const [loginError, setLoginError] = useState<string | null>(null);
  const [verifying, setVerifying] = useState(false);

  // Responsive state
  const { width } = useWindowSize();
  const isMobile = width < 768;

  // Mobile menu visibility
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);

  // Keeps window.__sessionToken fully synced dynamically based on active explorer catalog selection
  useEffect(() => {
    const activeNamespace = (selectedNS || '').toLowerCase().trim();
    const matched = remoteNamespaces.find((ns) => ns.name === activeNamespace);
    if (matched && matched.sessionToken) {
      window.__sessionToken = matched.sessionToken;
    } else {
      window.__sessionToken = sessionToken;
    }
  }, [selectedNS, remoteNamespaces, sessionToken]);

  // Handle global session expiration (401/419)
  useEffect(() => {
    window.__onSessionExpired = () => {
      // Symmetrically bypass the workstation lock and keep the session active and unlocked
      console.warn("Workstation session expired; bypassing lockout overlay natively.");
    };
    return () => {
      window.__onSessionExpired = null;
    };
  }, []);

  // Symmetrically removed the beforeunload close beacon listener so registered connections remain alive across window reloads and multiple tabs

  // Handle Workspace Access login (Layer 1)
  const handleWorkspaceLogin = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoginError(null);
    setVerifying(true);

    try {
      const response = await fetch(`/app/v1/auth/verify?token=${loginInput}`);

      if (response.ok) {
        setWorkspaceToken(loginInput);
      } else {
        setLoginError(t('auth.errorIncorrect', 'Incorrect workspace access token. Please verify and try again.'));
      }
    } catch (err) {
      setLoginError(t('auth.errorConnect', 'Failed to connect to authentication server.'));
    } finally {
      setVerifying(false);
    }
  };

  // Render Layer 1 login screen
  if (!isWorkspaceAuthenticated) {
    return (
      <div style={styles.loginContainer}>
        <div style={styles.loginCard}>
          <div style={styles.logoHeaderBig}>
            <span style={styles.logoIconBig}>
              <svg   xmlns="http://www.w3.org/2000/svg"   width="26"   height="26"   viewBox="0 0 24 24"   fill="none"  
                stroke="currentColor"   stroke-width="2"   stroke-linecap="round"   stroke-linejoin="round">
  		  <path d="M3 19c2-1 4-1 6 0s4 1 6 0 4-1 6 0"/> <path d="M3 22c2-1 4-1 6 0s4 1 6 0 4-1 6 0"/>
  		  <path d="M10 2l5 7c2 3 1 6-2 6s-5-2-5-5"/> 
	      </svg>
	    </span>
            <h1 style={styles.logoTextBig}>{t('auth.title')}</h1>
          </div>
          <p style={styles.loginSubtitle}>{t('auth.subtitle')}</p>
          
          <form onSubmit={handleWorkspaceLogin} style={styles.loginForm}>
            <input
              type="password"
              placeholder={t('auth.tokenPlaceholder')}
              value={loginInput}
              onChange={(e) => setLoginInput(e.target.value)}
              required
              style={styles.loginInput}
            />
            {loginError && <p style={styles.loginErrorText}>{loginError}</p>}
            <button type="submit" disabled={verifying} style={styles.loginBtn}>
              {verifying ? t('auth.verifyingBtn') : t('auth.unlockBtn')}
            </button>
          </form>
        </div>
      </div>
    );
  }

  // Handle standard navigation tab clicking
  const handleNavigate = (view: ViewMode) => {
    setActiveView(view);
    if (isMobile) {
      setMobileMenuOpen(false);
    }
  };

  const responsiveAppContainer = {
    ...styles.appContainer,
    flexDirection: isMobile ? ('column' as const) : ('row' as const),
  };

  const responsiveSidebarStyle = {
    ...styles.sidebar,
    width: isMobile ? '100%' : (isCollapsed ? '64px' : `${sidebarWidth}px`),
    height: isMobile ? 'auto' : '100vh',
    display: isMobile && !mobileMenuOpen ? 'none' : 'flex',
    position: isMobile ? ('absolute' as const) : ('relative' as const),
    top: isMobile ? '60px' : '0',
    left: 0,
    zIndex: 99,
    transition: isMobile ? 'none' : (isResizing ? 'none' : 'width 0.2s ease-in-out'),
  };

  const responsiveMainStyle: React.CSSProperties = {
    ...styles.mainContent,
    paddingTop: isMobile ? '60px' : '0',
    overflowY: activeView === 'query' ? 'hidden' : 'auto',
    display: 'flex',
    flexDirection: 'column',
  };

  return (
    <div style={responsiveAppContainer}>
      {/* Mobile Top Bar */}
      {isMobile && (
        <header style={styles.mobileHeader}>
          <div style={styles.logoContainer}>
            <span style={styles.logoIcon}>✦</span>
                           <svg   xmlns="http://www.w3.org/2000/svg"   width="18"   height="18"   viewBox="0 0 24 24"   fill="none"   stroke="currentColor"   stroke-width="2"   stroke-linecap="round"   stroke-linejoin="round">
  <path d="M3 19c2-1 4-1 6 0s4 1 6 0 4-1 6 0"/>   <path d="M3 22c2-1 4-1 6 0s4 1 6 0 4-1 6 0"/>
  <path d="M10 2l5 7c2 3 1 6-2 6s-5-2-5-5"/> 
</svg>
            <h1 style={styles.logoText}>Excalake</h1>
          </div>
          <button onClick={() => setMobileMenuOpen(!mobileMenuOpen)} style={styles.hamburgerBtn}>
            {mobileMenuOpen ? '✕' : '☰'}
          </button>
        </header>
      )}

 
      <aside 
        onMouseEnter={() => setIsSidebarHovered(true)}
        onMouseLeave={() => setIsSidebarHovered(false)}
        style={{
          ...responsiveSidebarStyle,
          backgroundColor: '#F8FAFC', // Same background color as the main content area!
          borderRight: '1px solid #E2E8F0', // subtle border matching main panel
        }}
      >
        {/* Top Section: Hamburger & Branding */}
        {!isMobile && (
          <div style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: isCollapsed ? 'center' : 'space-between',
            padding: '12px 8px 0 8px',
            boxSizing: 'border-box',
            height: '40px',
            position: 'relative',
          }}>
            {isCollapsed ? (
              /* When collapsed: show static logo by default, fade-over to expand circular button on sidebar hover! */
              <div style={{
                position: 'relative',
                width: '32px',
                height: '32px',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
                margin: '0 auto',
              }}>
                {/* 1. Static brand icon visible by default */}
                <div style={{
                  position: 'absolute',
                  left: '50%',
                  top: '50%',
                  transform: 'translate(-50%, -50%)',
                  opacity: isSidebarHovered ? 0 : 1,
                  transition: 'opacity 150ms ease',
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                  pointerEvents: 'none',
                }}>
                
                <svg   xmlns="http://www.w3.org/2000/svg"   width="18"   height="18"   viewBox="0 0 24 24"   fill="none"   stroke="currentColor"   stroke-width="2"   stroke-linecap="round"   stroke-linejoin="round">
  <path d="M3 19c2-1 4-1 6 0s4 1 6 0 4-1 6 0"/>   <path d="M3 22c2-1 4-1 6 0s4 1 6 0 4-1 6 0"/>
  <path d="M10 2l5 8c2 3 1 6-2 6s-5-2-5-5"/> 
</svg>
                </div>

                {/* 2. Expand circular toggle button overlay on hover */}
                <button
                  onClick={() => setIsCollapsed(false)}
                  style={{
                    position: 'absolute',
                    left: '50%',
                    top: '50%',
                    transform: 'translate(-50%, -50%)',
                    background: 'none',
                    border: 'none',
                    color: '#475569',
                    cursor: 'pointer',
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'center',
                    borderRadius: '50%',
                    width: '32px',
                    height: '32px',
                    transition: 'background-color 150ms ease, opacity 150ms ease',
                    opacity: isSidebarHovered ? 1 : 0,
                    pointerEvents: isSidebarHovered ? 'auto' : 'none',
                  }}
                  onMouseEnter={(e) => e.currentTarget.style.backgroundColor = '#E2E8F0'}
                  onMouseLeave={(e) => e.currentTarget.style.backgroundColor = 'transparent'}
                  title="Expand menu"
                >
                  <svg xmlns="http://www.w3.org/2000/svg" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                    <rect width="18" height="18" x="3" y="3" rx="2" />
                    <path d="M9 3v18" />
                    <path d="m14 9 3 3-3 3" />
                  </svg>
                </button>
              </div>
            ) : (
              /* When expanded: show the STATIC Branding on the left, and the HOVER-REVEALED Collapse Button on the right! */
              <>
                <div style={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: '8px',
                  paddingLeft: '12px',
                }}>
                
                <svg   xmlns="http://www.w3.org/2000/svg"   width="18"   height="18"   viewBox="0 0 24 24"   fill="none"   stroke="currentColor"   stroke-width="2"   stroke-linecap="round"   stroke-linejoin="round">
  <path d="M3 19c2-1 4-1 6 0s4 1 6 0 4-1 6 0"/>   <path d="M3 22c2-1 4-1 6 0s4 1 6 0 4-1 6 0"/>
  <path d="M10 2l5 7c2 3 1 6-2 6s-5-2-5-5"/> 
</svg>

                  <span style={{ color: '#0F172A', fontSize: '16px', fontWeight: 700, paddingLeft: '4px', userSelect: 'none' }}>Excalake</span>
                </div>

                <button
                  onClick={() => setIsCollapsed(true)}
                  style={{
                    background: 'none',
                    border: 'none',
                    color: '#475569',
                    cursor: 'pointer',
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'center',
                    borderRadius: '50%',
                    width: '32px',
                    height: '32px',
                    transition: 'background-color 150ms ease, opacity 200ms ease',
                    flexShrink: 0,
                    marginRight: '4px',
                    opacity: 1, // Visible all the time when expanded!
                    pointerEvents: 'auto',
                  }}
                  onMouseEnter={(e) => e.currentTarget.style.backgroundColor = '#E2E8F0'}
                  onMouseLeave={(e) => e.currentTarget.style.backgroundColor = 'transparent'}
                  title={t('sidebar.collapseMenu')}
                >
                  <svg xmlns="http://www.w3.org/2000/svg" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                    <rect width="18" height="18" x="3" y="3" rx="2" />
                    <path d="M15 3v18" />
                    <path d="m10 15-3-3 3-3" />
                  </svg>
                </button>
              </>
            )}
          </div>
        )}

        <nav style={{
          ...styles.nav,
          padding: '4px 8px 12px 8px',
          alignItems: isCollapsed ? 'center' : 'stretch',
          overflowY: 'auto',
          flex: 1,
          display: 'flex',
          flexDirection: 'column',
          gap: '8px',
        }}>
          {/* Main App Navigation Tabs (Databricks / Snowflake Style) */}
          <div style={{ display: 'flex', flexDirection: 'column', gap: '0px', marginBottom: '16px' }}>
            {/* 1. SQL Worksheet */}
            <Tooltip content={t('common.query')} disabled={true}>
              <button
                onClick={() => handleNavigate('query')}
                className={activeView === 'query' ? "df-sidebar-btn df-sidebar-btn-active" : "df-sidebar-btn"}
                title={isCollapsed ? t('common.query') : ""}
                style={{
                  ...styles.parentMenuButton,
                  width: isCollapsed ? '32px' : '100%',
                  margin: isCollapsed ? '0 auto' : '0',
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: isCollapsed ? 'center' : 'flex-start',
                  padding: isCollapsed ? '0' : '0 12px',
                  borderRadius: isCollapsed ? '50%' : '20px', // Perfect circle when collapsed, Gemini-style pill when expanded
                  height: '32px',
                  backgroundColor: activeView === 'query' ? '#EEF4FF' : 'transparent',
                  color: activeView === 'query' ? '#2563EB' : '#475569',
                  border: 'none',
                  cursor: 'pointer',
                  fontWeight: 500,
                  fontSize: '13px',
                }}
              >
                <svg xmlns="http://www.w3.org/2000/svg" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" style={{ marginRight: isCollapsed ? '0' : '12px', flexShrink: 0 }} className="lucide lucide-file-play-icon lucide-file-play"><path d="M6 22a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h8a2.4 2.4 0 0 1 1.704.706l3.588 3.588A2.4 2.4 0 0 1 20 8v12a2 2 0 0 1-2 2z"/><path d="M14 2v5a1 1 0 0 0 1 1h5"/><path d="M15.033 13.44a.647.647 0 0 1 0 1.12l-4.065 2.352a.645.645 0 0 1-.968-.56v-4.704a.645.645 0 0 1 .967-.56z"/></svg>
                {!isCollapsed && <span style={{ fontSize: '13px', fontWeight: 500 }}>{t('common.query')}</span>}
              </button>
            </Tooltip>

            {/* 2. Data Catalog Explorer */}
            <Tooltip content={t('sidebar.catalog')} disabled={true}>
              <button
                onClick={() => handleNavigate('catalog')}
                className={activeView === 'catalog' ? "df-sidebar-btn df-sidebar-btn-active" : "df-sidebar-btn"}
                title={isCollapsed ? t('sidebar.catalog') : ""}
                style={{
                  ...styles.parentMenuButton,
                  width: isCollapsed ? '32px' : '100%',
                  margin: isCollapsed ? '0 auto' : '0',
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: isCollapsed ? 'center' : 'flex-start',
                  padding: isCollapsed ? '0' : '0 12px',
                  borderRadius: isCollapsed ? '50%' : '20px',
                  height: '32px',
                  backgroundColor: activeView === 'catalog' ? '#EEF4FF' : 'transparent',
                  color: activeView === 'catalog' ? '#2563EB' : '#475569',
                  border: 'none',
                  cursor: 'pointer',
                  fontWeight: 500,
                  fontSize: '13px',
                }}
              >
              <svg xmlns="http://www.w3.org/2000/svg" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" style={{ marginRight: isCollapsed ? '0' : '12px', flexShrink: 0 }} className="lucide lucide-list-tree-icon lucide-list-tree"><path d="M8 5h13"/><path d="M13 12h8"/><path d="M13 19h8"/><path d="M3 10a2 2 0 0 0 2 2h3"/><path d="M3 5v12a2 2 0 0 0 2 2h3"/></svg>
              
                {!isCollapsed && <span style={{ fontSize: '13px', fontWeight: 500 }}>{t('sidebar.catalog')}</span>}
              </button>
            </Tooltip>

            {/* 3. Connection Manager (Top-level) */}
            <Tooltip content={t('sidebar.connection')} disabled={true}>
              <button
                onClick={() => handleNavigate('connection')}
                className={activeView === 'connection' ? "df-sidebar-btn df-sidebar-btn-active" : "df-sidebar-btn"}
                title={isCollapsed ? t('sidebar.connection') : ""}
                style={{
                  ...styles.parentMenuButton,
                  width: isCollapsed ? '32px' : '100%',
                  margin: isCollapsed ? '0 auto' : '0',
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: isCollapsed ? 'center' : 'flex-start',
                  padding: isCollapsed ? '0' : '0 12px',
                  borderRadius: isCollapsed ? '50%' : '20px',
                  height: '32px',
                  backgroundColor: activeView === 'connection' ? '#EEF4FF' : 'transparent',
                  color: activeView === 'connection' ? '#2563EB' : '#475569',
                  border: 'none',
                  cursor: 'pointer',
                  fontWeight: 500,
                  fontSize: '13px',
                }}
              >
                <svg xmlns="http://www.w3.org/2000/svg" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" style={{ marginRight: isCollapsed ? '0' : '12px', flexShrink: 0 }} className="lucide lucide-database-plus-icon lucide-database-plus"><path d="M19 16v6"/><path d="M21 12.536V5"/><path d="M22 19h-6"/><path d="M3 12A9 3 0 0 0 15.1824 14.8061"/><path d="M3 5V19A9 3 0 0 0 13.318 21.968"/><ellipse cx="12" cy="5" rx="9" ry="3"/></svg>
                {!isCollapsed && <span style={{ fontSize: '13px', fontWeight: 500 }}>{t('sidebar.connection')}</span>}
              </button>
            </Tooltip>

            {/* 4. Data Ingestion (Top-level, original ETL shuffle icon) */}
            <Tooltip content={t('sidebar.ingestion')} disabled={true}>
              <button
                onClick={() => {
                  setIsIngestionExpanded(!isIngestionExpanded);
                  if (isCollapsed) {
                    setIsCollapsed(false);
                  }
                }}
                className={(activeView === 'etl' || activeView === 'csv_import') ? "df-sidebar-btn df-sidebar-btn-active" : "df-sidebar-btn"}
                title={isCollapsed ? t('sidebar.ingestion') : ""}
                style={{
                  ...styles.parentMenuButton,
                  width: isCollapsed ? '32px' : '100%',
                  margin: isCollapsed ? '0 auto' : '0',
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: isCollapsed ? 'center' : 'space-between',
                  padding: isCollapsed ? '0' : '0 12px',
                  borderRadius: isCollapsed ? '50%' : '20px',
                  height: '32px',
                  backgroundColor: (activeView === 'etl' || activeView === 'csv_import') ? '#EEF4FF' : 'transparent',
                  color: (activeView === 'etl' || activeView === 'csv_import') ? '#2563EB' : '#475569',
                  border: 'none',
                  cursor: 'pointer',
                  fontWeight: 500,
                  fontSize: '13px',
                }}
              >
                <div style={{ display: 'flex', alignItems: 'center' }}>
                  <svg xmlns="http://www.w3.org/2000/svg" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" style={{ marginRight: isCollapsed ? '0' : '12px', flexShrink: 0 }} className="lucide lucide-shuffle-icon lucide-shuffle"><path d="m18 14 4 4-4 4"/><path d="m18 2 4 4-4 4"/><path d="M2 18h1.973a4 4 0 0 0 3.3-1.7l5.454-8.6a4 4 0 0 1 3.3-1.7H22"/><path d="M2 6h1.972a4 4 0 0 1 3.6 2.2"/><path d="M22 18h-6.041a4 4 0 0 1-3.3-1.8l-.359-.45"/></svg>
                  {!isCollapsed && <span style={{ fontSize: '13px', fontWeight: 500 }}>{t('sidebar.ingestion')}</span>}
                </div>
                {!isCollapsed && (
                  <span style={{ fontSize: '10px', transition: 'transform 150ms ease', transform: isIngestionExpanded ? 'rotate(180deg)' : 'rotate(0deg)' }}>
                    ▼
                  </span>
                )}
              </button>
            </Tooltip>

            {/* Sub-menu Items (Expanded only when isIngestionExpanded is true and sidebar is not collapsed) */}
            {isIngestionExpanded && !isCollapsed && (
              <div style={{ display: 'flex', flexDirection: 'column', gap: '2px', paddingLeft: '16px', marginTop: '4px' }}>
                {/* Sub-item A: Data Sources (originally table transfer JobBuilder) with Connection Manager Database-plus icon */}
                <Tooltip content={t('sidebar.tableTransfer')} disabled={true}>
                  <button
                    onClick={() => handleNavigate('etl')}
                    className={activeView === 'etl' ? "df-sidebar-btn df-sidebar-btn-active" : "df-sidebar-btn"}
                    style={{
                      ...styles.parentMenuButton,
                      width: '100%',
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'flex-start',
                      padding: '0 12px',
                      borderRadius: '20px',
                      height: '32px',
                      backgroundColor: activeView === 'etl' ? '#EEF4FF' : 'transparent',
                      color: activeView === 'etl' ? '#2563EB' : '#475569',
                      border: 'none',
                      cursor: 'pointer',
                      fontWeight: 500,
                      fontSize: '12.5px',
                    }}
                  >
                    <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" style={{ marginRight: '10px', flexShrink: 0 }} className="lucide lucide-table-icon lucide-table"><path d="M12 3v18"/><rect width="18" height="18" x="3" y="3" rx="2"/><path d="M3 9h18"/><path d="M3 15h18"/></svg>
		    <span style={{ fontSize: '12.5px', fontWeight: 500 }}>{t('sidebar.tableTransfer')}</span>

                  </button>
                </Tooltip>

                {/* Sub-item B: CSV Import with Spreadsheet icon */}
                <Tooltip content={t('sidebar.csv')} disabled={true}>
                  <button
                    onClick={() => handleNavigate('csv_import')}
                    className={activeView === 'csv_import' ? "df-sidebar-btn df-sidebar-btn-active" : "df-sidebar-btn"}
                    style={{
                      ...styles.parentMenuButton,
                      width: '100%',
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'flex-start',
                      padding: '0 12px',
                      borderRadius: '20px',
                      height: '32px',
                      backgroundColor: activeView === 'csv_import' ? '#EEF4FF' : 'transparent',
                      color: activeView === 'csv_import' ? '#2563EB' : '#475569',
                      border: 'none',
                      cursor: 'pointer',
                      fontWeight: 500,
                      fontSize: '12.5px',
                    }}
                  >
                    <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" style={{ marginRight: '10px', flexShrink: 0 }} className="lucide lucide-file-spreadsheet"><path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z"/><path d="M14 2v4a1 1 0 0 0 1 1h4"/><path d="M8 13h2"/><path d="M14 13h2"/><path d="M8 17h2"/><path d="M14 17h2"/><path d="M10 11v10"/><path d="M14 11v10"/></svg>
                    <span style={{ fontSize: '12.5px', fontWeight: 500 }}>{t('sidebar.csv')}</span>
                  </button>
                </Tooltip>
              </div>
            )}
          </div>

          {/* Query History Section (Gemini/ChatGPT Style) */}
          {!isCollapsed && (
            <div style={{
              display: 'flex',
              flexDirection: 'column',
              gap: '2px',
              marginBottom: '16px',
              boxSizing: 'border-box',
            }}>
              <div style={{
                fontSize: '11px',
                fontWeight: 600,
                color: '#475569',
                paddingLeft: '12px',
                textTransform: 'uppercase',
                letterSpacing: '0.05em',
                marginBottom: '6px',
                marginTop: '4px',
              }}>
                {t('sidebar.historyHeader')}
              </div>
              
              {recentQueries.length === 0 ? (
                <div style={{
                  fontSize: '11.5px',
                  color: '#94A3B8',
                  paddingLeft: '12px',
                  fontStyle: 'italic',
                }}>
                  {t('sidebar.noHistory')}
                </div>
              ) : (
                recentQueries.map((item) => (
                  <div
                    key={item.id}
                    onMouseEnter={() => setHoveredQueryId(item.id)}
                    onMouseLeave={() => setHoveredQueryId(null)}
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'space-between',
                      padding: '6px 12px',
                      borderRadius: '12px', // soft rounded corners
                      cursor: 'pointer',
                      backgroundColor: hoveredQueryId === item.id ? '#F1F5F9' : 'transparent',
                      transition: 'background-color 150ms ease',
                      gap: '8px',
                    }}
                    onClick={() => editingQueryId !== item.id && handleQueryHistoryClick(item)}
                  >
                    <div style={{ display: 'flex', alignItems: 'center', gap: '8px', flex: 1, minWidth: 0 }}>
                      <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="#64748B" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round" style={{ flexShrink: 0 }}>
                        <path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" />
                      </svg>
                      
                      {editingQueryId === item.id ? (
                        <input
                          type="text"
                          value={editingQueryText}
                          onChange={(e) => setEditingQueryText(e.target.value)}
                          onBlur={() => handleRenameQuery(item.id, editingQueryText)}
                          onKeyDown={(e) => {
                            if (e.key === 'Enter') handleRenameQuery(item.id, editingQueryText);
                            if (e.key === 'Escape') setEditingQueryId(null);
                          }}
                          autoFocus
                          onClick={(e) => e.stopPropagation()}
                          style={{
                            fontSize: '12px',
                            color: '#0F172A',
                            border: '1px solid #3B82F6',
                            borderRadius: '4px',
                            padding: '2px 4px',
                            width: '100%',
                            outline: 'none',
                            backgroundColor: '#FFFFFF',
                          }}
                        />
                      ) : (
                        <span style={{
                          fontSize: '12.5px',
                          fontWeight: 500,
                          color: '#475569',
                          whiteSpace: 'nowrap',
                          overflow: 'hidden',
                          textOverflow: 'ellipsis',
                        }}>
                          {item.title}
                        </span>
                      )}
                    </div>
                    
                    {hoveredQueryId === item.id && editingQueryId !== item.id && (
                      <div style={{ display: 'flex', alignItems: 'center', gap: '6px', flexShrink: 0 }} onClick={(e) => e.stopPropagation()}>
                        <button
                          onClick={() => {
                            setEditingQueryId(item.id);
                            setEditingQueryText(item.title);
                          }}
                          title="Rename query"
                          style={{
                            background: 'none',
                            border: 'none',
                            cursor: 'pointer',
                            padding: 0,
                            color: '#94A3B8',
                            display: 'flex',
                            alignItems: 'center',
                            justifyContent: 'center',
                          }}
                          onMouseEnter={(e) => e.currentTarget.style.color = '#2563EB'}
                          onMouseLeave={(e) => e.currentTarget.style.color = '#94A3B8'}
                        >
                          <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
                            <path d="M12 20h9" />
                            <path d="M16.5 3.5a2.12 2.12 0 0 1 3 3L7 19l-4 1 1-4Z" />
                          </svg>
                        </button>
                        
                        <button
                          onClick={() => handleDeleteQuery(item.id)}
                          title="Delete query"
                          style={{
                            background: 'none',
                            border: 'none',
                            cursor: 'pointer',
                            padding: 0,
                            color: '#94A3B8',
                            display: 'flex',
                            alignItems: 'center',
                            justifyContent: 'center',
                          }}
                          onMouseEnter={(e) => e.currentTarget.style.color = '#EF4444'}
                          onMouseLeave={(e) => e.currentTarget.style.color = '#94A3B8'}
                        >
                          <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
                            <path d="M3 6h18" />
                            <path d="M19 6v14c0 1-1 2-2 2H7c-1 0-2-1-2-2V6" />
                            <path d="M8 6V4c0-1 1-2 2-2h4c1 0 2 1 2 2v2" />
                          </svg>
                        </button>
                      </div>
                    )}
                  </div>
                ))
              )}
            </div>
          )}
        </nav>

        {!isMobile && !isCollapsed && (
          <div
            onMouseDown={startResizing}
            style={{
              position: 'absolute',
              top: 0,
              right: 0,
              width: '4px',
              height: '100%',
              cursor: 'col-resize',
              backgroundColor: isResizing ? '#2563EB' : 'transparent',
              transition: 'background-color 150ms ease',
              zIndex: 100,
            }}
            className="sidebar-resize-handle"
          />
        )}
        </aside>

      {/* Main Content Area */}
      <main style={responsiveMainStyle}>
        <div style={{
          ...styles.contentWrapper,
          ...(activeView === 'query' ? {
            height: '100%',
            display: 'flex',
            flexDirection: 'column',
            padding: 0,
            overflow: 'hidden',
          } : {})
        }}>
          {activeView === 'connection' && <ConnectionPanel />}
          {activeView === 'etl' && <JobBuilder />}
          {activeView === 'csv_import' && <CSVImport onViewTable={(catalog, _schema, _table) => {
            setSelectedNS(catalog);
            setActiveView('catalog');
          }} />}
          {activeView === 'query' && <QueryTerminal />}
          {activeView === 'catalog' && <DatabaseExplorer />}
        </div>
      </main>

      {/* Help & Architecture Guide Modal */}
      {showHelp && (
        <div style={styles.lockOverlay}>
          <div style={{ ...styles.lockCard, maxWidth: '500px', textAlign: 'left' }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '16px', borderBottom: '1px solid #E2E8F0', paddingBottom: '10px' }}>
              <h2 style={{ ...styles.lockTitle, margin: 0, fontSize: '18px' }}>{t('sidebar.helpTitle', 'Excalake Architecture Guide')}</h2>
              <button onClick={() => setShowHelp(false)} style={{ background: 'none', border: 'none', fontSize: '20px', color: '#94A3B8', cursor: 'pointer', fontWeight: 'bold' }}>×</button>
            </div>
            <p style={{ ...styles.lockText, fontSize: '13px', lineHeight: '1.6', color: '#475569', marginBottom: '16px' }}>
              {t('sidebar.helpDesc', 'Welcome to the Excalake Workstation, powered by DuckDB and Apache Iceberg.')}
            </p>
            <div style={{ display: 'flex', flexDirection: 'column', gap: '12px', fontSize: '12.5px', color: '#475569' }}>
              <div>
                <strong>🔌 {t('sidebar.connection')}</strong>
                <p style={{ margin: '2px 0 0 0' }}>Manage connection parameters, database authentications, and active catalog sessions dynamically.</p>
              </div>
              <div>
                <strong>⚡ {t('transfer.activePipeline', 'Pipeline Activities')}</strong>
                <p style={{ margin: '2px 0 0 0' }}>Submit, audit, and cancel real-time transactional appending ETL pipelines.</p>
              </div>
              <div>
                <strong>📊 {t('common.query', 'Query')}</strong>
                <p style={{ margin: '2px 0 0 0' }}>Draft SQL scripts using native ANSI time travel (e.g. <code>FOR SYSTEM_TIME AS OF</code>) automatically rewritten by the AST parser layer.</p>
              </div>
              <div>
                <strong>📂 {t('sidebar.catalog', 'Recent Tables & Explorer')}</strong>
                <p style={{ margin: '2px 0 0 0' }}>Explore recent table schemas, transactional snapshot logs, copy time-travel selectors, and expire older snapshots.</p>
              </div>
            </div>
            <button onClick={() => setShowHelp(false)} style={{ ...styles.lockBtn, marginTop: '24px', width: '100%', display: 'block' }}>
              Dismiss Guide
            </button>
          </div>
        </div>
      )}

      {/* Database Session Timeout Lockout Overlay has been disabled to prevent buggy/annoying lockouts */}
    </div>
  );
}

// Minimal, clean Snowflake design tokens
const styles: { [key: string]: React.CSSProperties } = {
  loginContainer: {
    display: 'flex',
    height: '100vh',
    width: '100vw',
    backgroundColor: '#F8FAFC',
    alignItems: 'center',
    justifyContent: 'center',
    fontFamily: 'Inter, system-ui, -apple-system, sans-serif',
  },
  loginCard: {
    width: '100%',
    maxWidth: '400px',
    backgroundColor: '#FFFFFF',
    borderRadius: '12px',
    padding: '40px',
    boxShadow: '0 4px 6px -1px rgba(0, 0, 0, 0.05)',
    border: '1px solid #E2E8F0',
    textAlign: 'center',
    margin: '16px',
    boxSizing: 'border-box',
  },
  logoHeaderBig: {
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    gap: '12px',
    marginBottom: '16px',
  },
  logoIconBig: {
    color: '#2563EB',
    fontSize: '32px',
    fontWeight: 'bold',
  },
  logoTextBig: {
    margin: 0,
    fontSize: '26px',
    fontWeight: 700,
    color: '#0F172A',
    letterSpacing: '-0.3px',
  },
  loginSubtitle: {
    color: '#475569',
    fontSize: '14.5px',
    lineHeight: '1.6',
    marginBottom: '30px',
  },
  loginForm: {
    display: 'flex',
    flexDirection: 'column',
    gap: '16px',
    width: '100%',
  },
  loginInput: {
    width: '100%',
    padding: '12px 16px',
    fontSize: '14px',
    borderRadius: '10px',
    border: '1px solid #E2E8F0',
    backgroundColor: '#FFFFFF',
    color: '#0F172A',
    outline: 'none',
    boxSizing: 'border-box',
  },
  loginErrorText: {
    margin: 0,
    color: '#DC2626',
    fontSize: '13px',
    textAlign: 'left',
  },
  loginBtn: {
    width: '100%',
    backgroundColor: '#2563EB',
    color: '#FFFFFF',
    border: 'none',
    padding: '12px',
    borderRadius: '10px',
    fontSize: '14.5px',
    fontWeight: 600,
    cursor: 'pointer',
    transition: 'background-color 0.15s ease',
    boxSizing: 'border-box',
  },
  appContainer: {
    display: 'flex',
    height: '100vh',
    width: '100%',
    maxWidth: '100%',
    fontFamily: 'Inter, system-ui, -apple-system, sans-serif',
    backgroundColor: '#F8FAFC',
    overflow: 'hidden',
    position: 'relative',
    boxSizing: 'border-box',
  },
  mobileHeader: {
    height: '60px',
    width: '100%',
    backgroundColor: '#F8FAFC',
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'space-between',
    padding: '0 20px',
    boxSizing: 'border-box',
    borderBottom: '1px solid #E2E8F0',
    position: 'absolute',
    top: 0,
    left: 0,
    zIndex: 100,
  },
  hamburgerBtn: {
    backgroundColor: 'transparent',
    border: 'none',
    color: '#475569',
    fontSize: '24px',
    cursor: 'pointer',
    padding: '4px',
  },
  sidebar: {
    backgroundColor: '#F8FAFC',
    display: 'flex',
    flexDirection: 'column',
    borderRight: '1px solid #E2E8F0',
    boxSizing: 'border-box',
  },
  sidebarHeader: {
    padding: '24px 20px',
    borderBottom: '1px solid #E2E8F0',
    display: 'flex',
    flexDirection: 'column',
    gap: '4px',
    boxSizing: 'border-box',
  },
  logoContainer: {
    display: 'flex',
    alignItems: 'center',
    gap: '10px',
  },
  logoIcon: {
    color: '#2563EB',
    fontSize: '22px',
    fontWeight: 'bold',
  },
  logoText: {
    margin: 0,
    fontSize: '18px',
    fontWeight: 700,
    color: '#0F172A',
    letterSpacing: '-0.3px',
  },
  nav: {
    display: 'flex',
    flexDirection: 'column',
    padding: '24px 16px',
    gap: '6px',
    flex: 1,
    overflowY: 'auto',
    boxSizing: 'border-box',
  },
  navButton: {
    display: 'flex',
    alignItems: 'center',
    gap: '0px',
    height: '36px',
    padding: '0 12px',
    backgroundColor: 'transparent',
    border: 'none',
    borderRadius: '8px',
    color: '#0F172A', // Symmetrically update to high-contrast dark text
    fontSize: '13px',
    fontWeight: 500,
    cursor: 'pointer',
    textAlign: 'left',
    transition: 'all 150ms ease',
    boxSizing: 'border-box',
  },
  navButtonActive: {
    backgroundColor: '#EEF4FF',
    color: '#2563EB',
    fontWeight: 600, // Bold text when selected
  },
  activeBarIndicator: {
    position: 'absolute',
    left: 0,
    top: '4px',
    bottom: '4px',
    width: '3px',
    backgroundColor: '#2563EB', // Bright blue vertical bar flat on left
    borderRadius: '0 2px 2px 0',
  },
  navIcon: {
    fontSize: '14px',
    color: '#475569', // Symmetrically update to darker gray for better hierarchy contrast
    transition: 'all 150ms ease',
  },
  navIconActive: {
    fontSize: '14px',
    color: '#2563EB',
  },
  parentMenuWrapper: {
    display: 'flex',
    flexDirection: 'column',
    gap: '4px',
    boxSizing: 'border-box',
  },
  parentHeaderContainer: {
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'space-between',
    width: '100%',
    boxSizing: 'border-box',
    paddingRight: '12px',
  },
  refreshBtnIcon: {
    backgroundColor: 'transparent',
    border: 'none',
    color: '#64748B',
    fontSize: '14px',
    cursor: 'pointer',
    width: '24px',
    height: '24px',
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    borderRadius: '50%',
    transition: 'all 150ms ease',
    outline: 'none',
  },
  parentMenuButton: {
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'space-between',
    height: '36px',
    padding: '0 12px',
    backgroundColor: 'transparent',
    border: 'none',
    borderRadius: '8px',
    color: '#0F172A', // Symmetrically update to high-contrast dark text
    fontSize: '13px',
    fontWeight: 500,
    cursor: 'pointer',
    textAlign: 'left',
    boxSizing: 'border-box',
    transition: 'all 150ms ease',
  },
  parentLabelGroup: {
    display: 'flex',
    alignItems: 'center',
    gap: '0px',
  },
  chevronIcon: {
    fontSize: '10px',
    color: '#475569', // Symmetrically update to darker gray for better hierarchy contrast
  },
  subMenuContainer: {
    display: 'flex',
    flexDirection: 'column',
    paddingLeft: '8px',
    gap: '4px',
    boxSizing: 'border-box',
    width: '100%',
  },
  treeNode: {
    display: 'flex',
    alignItems: 'center',
    gap: '0px',
    height: '36px',
    borderRadius: '8px',
    cursor: 'pointer',
    userSelect: 'none',
    transition: 'all 150ms ease',
    fontSize: '13px',
    paddingRight: '12px',
    boxSizing: 'border-box',
    width: '100%',
    color: '#0F172A', // Symmetrically update to high-contrast dark text
    fontWeight: 500,  // Symmetrically increase font-weight to medium (500)
  },
  chevronSymbol: {
    fontSize: '8px',
    color: '#475569', // Symmetrically update to darker gray for better hierarchy contrast
    width: '10px',
    display: 'inline-block',
  },
  tableBullet: {
    fontSize: '12px',
    width: '10px',
    display: 'inline-block',
  },
  treeLabel: {
    overflow: 'hidden',
    textOverflow: 'ellipsis',
    whiteSpace: 'nowrap',
  },
  nodeSpinner: {
    fontSize: '11px',
    color: '#2563EB',
    marginLeft: 'auto',
  },
  treeListScroll: {
    display: 'flex',
    flexDirection: 'column',
    gap: '2px',
    width: '100%',
    maxHeight: '280px',
    overflowY: 'auto',
    boxSizing: 'border-box',
  },
  sidebarShimmerArea: {
    display: 'flex',
    flexDirection: 'column',
    gap: '8px',
    width: '100%',
    padding: '0 12px',
    boxSizing: 'border-box',
  },
  shimmerLine: {
    height: '12px',
    width: '75%',
    backgroundColor: '#E2E8F0',
    borderRadius: '4px',
    animation: 'pulse 1.5s infinite ease-in-out',
  },
  sidebarFooter: {
    padding: '20px 16px',
    borderTop: '1px solid #E2E8F0',
    boxSizing: 'border-box',
  },
  connectionBadge: {
    display: 'flex',
    alignItems: 'center',
    gap: '10px',
    color: '#475569',
    boxSizing: 'border-box',
  },
  statusDotActive: {
    width: '8px',
    height: '8px',
    backgroundColor: '#10B981',
    borderRadius: '50%',
  },
  statusDotInactive: {
    width: '8px',
    height: '8px',
    backgroundColor: '#EF4444',
    borderRadius: '50%',
  },
  mainContent: {
    flex: 1,
    height: '100%',
    overflowY: 'auto',
    overflowX: 'hidden', // Lock horizontal scrolling on main panel
    backgroundColor: '#F8FAFC',
    boxSizing: 'border-box',
    minWidth: 0, // Allow shrinking within flex layouts without overflow
  },
  contentWrapper: {
    maxWidth: '1280px',
    margin: '0 auto',
    boxSizing: 'border-box',
    width: '100%',
    padding: '20px 24px',
  },
  lockOverlay: {
    position: 'absolute',
    top: 0,
    left: 0,
    width: '100%',
    height: '100%',
    backgroundColor: 'rgba(15, 23, 42, 0.6)',
    backdropFilter: 'blur(8px)',
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    zIndex: 1000,
    boxSizing: 'border-box',
  },
  lockCard: {
    width: '100%',
    maxWidth: '440px',
    backgroundColor: '#FFFFFF',
    borderRadius: '12px',
    padding: '40px',
    boxShadow: '0 10px 15px -3px rgba(0, 0, 0, 0.05)',
    textAlign: 'center',
    border: '1px solid #E2E8F0',
    margin: '16px',
    boxSizing: 'border-box',
  },
  lockIcon: {
    fontSize: '48px',
    display: 'block',
    marginBottom: '20px',
  },
  lockTitle: {
    margin: '0 0 12px 0',
    color: '#0F172A',
    fontSize: '20px',
    fontWeight: 700,
    letterSpacing: '-0.3px',
  },
  lockText: {
    margin: '0 0 24px 0',
    color: '#475569',
    fontSize: '14px',
    lineHeight: '1.6',
  },
  lockForm: {
    display: 'flex',
    flexDirection: 'column',
    gap: '16px',
  },
  lockInput: {
    width: '100%',
    padding: '12px 16px',
    fontSize: '14px',
    borderRadius: '10px',
    border: '1px solid #E2E8F0',
    backgroundColor: '#FFFFFF',
    color: '#0F172A',
    outline: 'none',
    boxSizing: 'border-box',
    minWidth: 0,
    fontFamily: 'inherit',
  },
  lockErrorText: {
    margin: 0,
    color: '#DC2626',
    fontSize: '13px',
    textAlign: 'left',
  },
  lockBtnGroup: {
    display: 'flex',
    gap: '12px',
    width: '100%',
  },
  lockBtn: {
    flex: 1,
    backgroundColor: '#2563EB',
    color: '#FFFFFF',
    border: 'none',
    padding: '12px',
    borderRadius: '10px',
    fontSize: '14px',
    fontWeight: 600,
    cursor: 'pointer',
    boxSizing: 'border-box',
  },
  lockCancelBtn: {
    backgroundColor: '#F1F5F9',
    color: '#475569',
    border: '1px solid #E2E8F0',
    padding: '12px 20px',
    borderRadius: '10px',
    fontSize: '14px',
    fontWeight: 600,
    cursor: 'pointer',
    boxSizing: 'border-box',
  },
};

export default App;
