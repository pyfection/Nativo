import { useState, useEffect, ReactNode } from 'react';
import { BrowserRouter as Router, Routes, Route, Navigate, useLocation } from 'react-router-dom';
import { AuthProvider, useAuth } from './contexts/AuthContext';
import { UILanguageProvider } from './contexts/UILanguageContext';
import AppLayout from './components/layouts/AppLayout';
import Home from './pages/Home';
import Login from './pages/Login';
import ForgotPassword from './pages/ForgotPassword';
import ResetPassword from './pages/ResetPassword';
import VerifyEmail from './pages/VerifyEmail';
import Register from './pages/Register';
import Languages from './pages/Languages';
import WordList from './pages/WordList';
import AddWord from './pages/AddWord';
import WordDetail from './pages/WordDetail';
import WritingStandard from './pages/WritingStandard';
import Dictionary from './pages/Dictionary';
import SpellingLookup from './pages/SpellingLookup';
import DocumentList from './pages/DocumentList';
import DocumentDetail from './pages/DocumentDetail';
import AddDocument from './pages/AddDocument';
import EditDocument from './pages/EditDocument';
import DocumentLinking from './pages/DocumentLinking';
import AudioList from './pages/AudioList';
import ContributorsList from './pages/ContributorsList';
import GuidedReader from './pages/GuidedReader';
import Learn from './pages/Learn';
import Review from './pages/Review';
import Stories from './pages/Stories';
import StoryEditor from './pages/StoryEditor';
import Contribute from './pages/Contribute';
import ApiTokens from './pages/ApiTokens';
import DeleteAccount from './pages/DeleteAccount';
import languageService, { LanguageResponse } from './services/languageService';
import { API_URL } from './services/api';
import { getThemeStyles } from './styles/theme';
import './App.css';

// Frontend Language type with color scheme
export interface Language {
  id: string;
  name: string;
  nativeName: string;
  iso: string;
  description: string;
  managed: boolean;
  /** Document promoted as this language's writing standard, or null. */
  writingStandardDocumentId: string | null;
  colorScheme: {
    primary: string;
    secondary: string;
    accent: string;
    background: string;
  };
}

// Default color scheme for languages without DB-stored colours. Only
// `primary` is used for the UI: `getThemeStyles()` in styles/theme.ts derives
// the language accent from it.
const DEFAULT_COLOR_SCHEME = {
  primary: '#5DA9E9',
  secondary: '#06243f',
  accent: '#A9C2BD',
  background: '#0a2733',
};

// Convert API language to frontend Language type
function convertLanguage(apiLang: LanguageResponse): Language {
  return {
    id: apiLang.id,
    name: apiLang.name,
    nativeName: apiLang.native_name || apiLang.name,
    iso: apiLang.iso_639_3 || '',
    description: apiLang.description || '',
    managed: apiLang.managed,
    writingStandardDocumentId: apiLang.writing_standard_document_id ?? null,
    colorScheme: {
      primary: apiLang.primary_color || DEFAULT_COLOR_SCHEME.primary,
      secondary: apiLang.secondary_color || DEFAULT_COLOR_SCHEME.secondary,
      accent: apiLang.accent_color || DEFAULT_COLOR_SCHEME.accent,
      background: apiLang.background_color || DEFAULT_COLOR_SCHEME.background,
    },
  };
}

const SELECTED_LANGUAGE_KEY = 'nativo_selected_language_id';

interface ProtectedRouteProps {
  children: ReactNode;
}

function ProtectedRoute({ children }: ProtectedRouteProps) {
  const { isAuthenticated, loading } = useAuth();
  const location = useLocation();

  if (loading) {
    return (
      <div className="app-loading" style={{ padding: '2rem', textAlign: 'center' }}>
        <div className="loading-spinner"></div>
        <p>Checking authentication...</p>
      </div>
    );
  }

  if (!isAuthenticated) {
    return <Navigate to="/login" replace state={{ from: location }} />;
  }

  return <>{children}</>;
}

function App() {
  const [languages, setLanguages] = useState<Language[]>([]);
  const [selectedLanguage, setSelectedLanguage] = useState<Language | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // Fetch languages on mount
  useEffect(() => {
    const fetchLanguages = async () => {
      try {
        setLoading(true);
        // First get the list of languages
        const languageList = await languageService.getAll();

        // Then fetch full details for each language (to get colors)
        const languagesWithDetails = await Promise.all(
          languageList.map(lang => languageService.getById(lang.id))
        );

        // Convert to frontend format
        const convertedLanguages = languagesWithDetails.map(convertLanguage);
        setLanguages(convertedLanguages);

        // Try to restore previously selected language from localStorage
        const savedLanguageId = localStorage.getItem(SELECTED_LANGUAGE_KEY);
        let languageToSelect = convertedLanguages[0]; // Default to first language

        if (savedLanguageId) {
          const savedLanguage = convertedLanguages.find(lang => lang.id === savedLanguageId);
          if (savedLanguage) {
            languageToSelect = savedLanguage;
          }
        }

        if (languageToSelect) {
          setSelectedLanguage(languageToSelect);
        }
      } catch (err) {
        console.error('Failed to fetch languages:', err);
        setError(navigator.onLine ? 'Failed to load languages' : "You're offline. Connect to the internet and retry.");
      } finally {
        setLoading(false);
      }
    };

    fetchLanguages();
  }, []);

  // Save selected language to localStorage whenever it changes
  useEffect(() => {
    if (selectedLanguage) {
      localStorage.setItem(SELECTED_LANGUAGE_KEY, selectedLanguage.id);
    }
  }, [selectedLanguage]);

  // Push the per-language accent onto <html>, where index.css derives
  // --accent / --accent-deep from it for the active light/dark theme.
  useEffect(() => {
    if (!selectedLanguage) return;
    const styles = getThemeStyles(selectedLanguage) as Record<string, string>;
    const root = document.documentElement;
    Object.entries(styles).forEach(([key, value]) => {
      root.style.setProperty(key, value);
    });
  }, [selectedLanguage]);

  // Show loading state
  if (loading) {
    return (
      <div className="app-loading" style={{ padding: '2rem', textAlign: 'center' }}>
        <div className="loading-spinner"></div>
        <p>Loading languages...</p>
      </div>
    );
  }

  // Show error state
  if (error) {
    return (
      <div className="app-error" style={{ padding: '2rem', textAlign: 'center' }}>
        <h2>Error</h2>
        <p>{error}</p>
        <p style={{ fontSize: '0.875rem', color: 'var(--cream-dim)' }}>Backend: {API_URL}</p>
        <button onClick={() => window.location.reload()} style={{ marginTop: '1rem', padding: '0.5rem 1rem', cursor: 'pointer' }}>Retry</button>
      </div>
    );
  }

  // Show message if no languages found
  if (languages.length === 0) {
    return (
      <div className="app-empty" style={{ padding: '2rem', textAlign: 'center' }}>
        <h2>No Languages Found</h2>
        <p>No endangered languages have been added to the database yet.</p>
      </div>
    );
  }

  return (
    <Router basename={import.meta.env.BASE_URL}>
      <AuthProvider>
        <UILanguageProvider languages={languages}>
        <div className="app">
          <Routes>
            <Route
              path="/"
              element={
                <AppLayout
                  selectedLanguage={selectedLanguage!}
                  onLanguageChange={setSelectedLanguage}
                  languages={languages}
                >
                  <Home
                    selectedLanguage={selectedLanguage!}
                    onLanguageChange={setSelectedLanguage}
                    languages={languages}
                  />
                </AppLayout>
              }
            />
            <Route path="/login" element={<Login />} />
            <Route path="/register" element={<Register />} />
            <Route path="/forgot-password" element={<ForgotPassword />} />
            <Route path="/reset-password" element={<ResetPassword />} />
            <Route path="/verify-email" element={<VerifyEmail />} />

            {/* Learning path — public; guests see the cold-start line */}
            <Route
              path="/learn"
              element={
                <AppLayout
                  selectedLanguage={selectedLanguage!}
                  onLanguageChange={setSelectedLanguage}
                  languages={languages}
                >
                  <Learn selectedLanguage={selectedLanguage!} />
                </AppLayout>
              }
            />

            {/* Guided reading — public; taps show glosses, progress needs an account */}
            <Route
              path="/learn/:documentId"
              element={
                <AppLayout
                  selectedLanguage={selectedLanguage!}
                  onLanguageChange={setSelectedLanguage}
                  languages={languages}
                >
                  <GuidedReader
                    selectedLanguage={selectedLanguage!}
                    languages={languages}
                  />
                </AppLayout>
              }
            />

            {/* Audio listing — public, read-only */}
            <Route
              path="/audio"
              element={
                <AppLayout
                  selectedLanguage={selectedLanguage!}
                  onLanguageChange={setSelectedLanguage}
                  languages={languages}
                >
                  <AudioList selectedLanguage={selectedLanguage!} />
                </AppLayout>
              }
            />

            {/* Contributors — public, read-only */}
            <Route
              path="/contributors"
              element={
                <AppLayout
                  selectedLanguage={selectedLanguage!}
                  onLanguageChange={setSelectedLanguage}
                  languages={languages}
                >
                  <ContributorsList selectedLanguage={selectedLanguage!} />
                </AppLayout>
              }
            />

            {/* Languages — public, read-only browsing; join actions require auth */}
            <Route
              path="/languages"
              element={
                <AppLayout
                  selectedLanguage={selectedLanguage!}
                  onLanguageChange={setSelectedLanguage}
                  languages={languages}
                >
                  <Languages />
                </AppLayout>
              }
            />
            {/* Public read-only writing-standard reference per language. */}
            <Route
              path="/languages/:id/standard"
              element={
                <AppLayout
                  selectedLanguage={selectedLanguage!}
                  onLanguageChange={setSelectedLanguage}
                  languages={languages}
                >
                  <WritingStandard
                    selectedLanguage={selectedLanguage!}
                    languages={languages}
                  />
                </AppLayout>
              }
            />

            {/* Word Routes — listing is public, adding requires auth */}
            <Route
              path="/words"
              element={
                <AppLayout
                  selectedLanguage={selectedLanguage!}
                  onLanguageChange={setSelectedLanguage}
                  languages={languages}
                >
                  <WordList selectedLanguage={selectedLanguage!} />
                </AppLayout>
              }
            />
            <Route
              path="/words/add"
              element={
                <ProtectedRoute>
                  <AppLayout
                    selectedLanguage={selectedLanguage!}
                    onLanguageChange={setSelectedLanguage}
                    languages={languages}
                  >
                    <AddWord selectedLanguage={selectedLanguage!} languages={languages} />
                  </AppLayout>
                </ProtectedRoute>
              }
            />
            {/* Dictionary entry detail / edit */}
            <Route
              path="/words/:id"
              element={
                <AppLayout
                  selectedLanguage={selectedLanguage!}
                  onLanguageChange={setSelectedLanguage}
                  languages={languages}
                >
                  <WordDetail
                    selectedLanguage={selectedLanguage!}
                    languages={languages}
                  />
                </AppLayout>
              }
            />

            {/* Review queue — pending suggestions, for verifiers */}
            <Route
              path="/review"
              element={
                <ProtectedRoute>
                  <AppLayout
                    selectedLanguage={selectedLanguage!}
                    onLanguageChange={setSelectedLanguage}
                    languages={languages}
                  >
                    <Review selectedLanguage={selectedLanguage!} languages={languages} />
                  </AppLayout>
                </ProtectedRoute>
              }
            />

            {/* Quick Contribute — one small task at a time */}
            <Route
              path="/contribute"
              element={
                <ProtectedRoute>
                  <AppLayout
                    selectedLanguage={selectedLanguage!}
                    onLanguageChange={setSelectedLanguage}
                    languages={languages}
                  >
                    <Contribute selectedLanguage={selectedLanguage!} languages={languages} />
                  </AppLayout>
                </ProtectedRoute>
              }
            />

            {/* AI story generator — editors write stories chapter by chapter */}
            <Route
              path="/stories"
              element={
                <ProtectedRoute>
                  <AppLayout
                    selectedLanguage={selectedLanguage!}
                    onLanguageChange={setSelectedLanguage}
                    languages={languages}
                  >
                    <Stories selectedLanguage={selectedLanguage!} languages={languages} />
                  </AppLayout>
                </ProtectedRoute>
              }
            />
            <Route
              path="/stories/:storyId"
              element={
                <ProtectedRoute>
                  <AppLayout
                    selectedLanguage={selectedLanguage!}
                    onLanguageChange={setSelectedLanguage}
                    languages={languages}
                  >
                    <StoryEditor languages={languages} />
                  </AppLayout>
                </ProtectedRoute>
              }
            />

            {/* Personal API tokens — for the MCP server and scripts */}
            <Route
              path="/account/tokens"
              element={
                <ProtectedRoute>
                  <AppLayout
                    selectedLanguage={selectedLanguage!}
                    onLanguageChange={setSelectedLanguage}
                    languages={languages}
                  >
                    <ApiTokens />
                  </AppLayout>
                </ProtectedRoute>
              }
            />

            {/* Delete your own account (required by the app stores) */}
            <Route
              path="/account/delete"
              element={
                <ProtectedRoute>
                  <AppLayout
                    selectedLanguage={selectedLanguage!}
                    onLanguageChange={setSelectedLanguage}
                    languages={languages}
                  >
                    <DeleteAccount />
                  </AppLayout>
                </ProtectedRoute>
              }
            />

            {/* Dictionary — public, read-only search */}
            <Route
              path="/dictionary"
              element={
                <AppLayout
                  selectedLanguage={selectedLanguage!}
                  onLanguageChange={setSelectedLanguage}
                  languages={languages}
                >
                  <Dictionary
                    selectedLanguage={selectedLanguage!}
                    languages={languages}
                  />
                </AppLayout>
              }
            />

            {/* Spelling lookup — public, read-only */}
            <Route
              path="/spelling"
              element={
                <AppLayout
                  selectedLanguage={selectedLanguage!}
                  onLanguageChange={setSelectedLanguage}
                  languages={languages}
                >
                  <SpellingLookup selectedLanguage={selectedLanguage!} />
                </AppLayout>
              }
            />

            {/* Speech to text now lives in each card of the Audio page */}
            <Route path="/transcribe" element={<Navigate to="/audio" replace />} />

            {/* Document Routes — reading is public; add/edit/link require auth */}
            <Route
              path="/documents"
              element={
                <AppLayout
                  selectedLanguage={selectedLanguage!}
                  onLanguageChange={setSelectedLanguage}
                  languages={languages}
                >
                  <DocumentList selectedLanguage={selectedLanguage!} />
                </AppLayout>
              }
            />
            <Route
              path="/documents/:documentId"
              element={
                <AppLayout
                  selectedLanguage={selectedLanguage!}
                  onLanguageChange={setSelectedLanguage}
                  languages={languages}
                >
                  <DocumentDetail
                    selectedLanguage={selectedLanguage!}
                    languages={languages}
                  />
                </AppLayout>
              }
            />
            <Route
              path="/documents/:documentId/link"
              element={
                <ProtectedRoute>
                  <AppLayout
                    selectedLanguage={selectedLanguage!}
                    onLanguageChange={setSelectedLanguage}
                    languages={languages}
                  >
                    <DocumentLinking
                      selectedLanguage={selectedLanguage!}
                      languages={languages}
                    />
                  </AppLayout>
                </ProtectedRoute>
              }
            />
            <Route
              path="/documents/:documentId/edit"
              element={
                <ProtectedRoute>
                  <AppLayout
                    selectedLanguage={selectedLanguage!}
                    onLanguageChange={setSelectedLanguage}
                    languages={languages}
                  >
                    <EditDocument
                      selectedLanguage={selectedLanguage!}
                      languages={languages}
                    />
                  </AppLayout>
                </ProtectedRoute>
              }
            />
            <Route
              path="/documents/add"
              element={
                <ProtectedRoute>
                  <AppLayout
                    selectedLanguage={selectedLanguage!}
                    onLanguageChange={setSelectedLanguage}
                    languages={languages}
                  >
                    <AddDocument selectedLanguage={selectedLanguage!} />
                  </AppLayout>
                </ProtectedRoute>
              }
            />
          </Routes>
        </div>
        </UILanguageProvider>
      </AuthProvider>
    </Router>
  );
}

export default App;
