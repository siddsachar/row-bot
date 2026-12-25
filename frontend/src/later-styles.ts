/*
 * The styles of the screens whose code loads after the first screen is up
 * (`loadTheRest`). They come with the first load too, last, where they
 * applied when they came later: a stylesheet added while a chat is on screen
 * lays the whole window out again.
 */
import './features/settings/activity.css';
import './features/settings/payments.css';
import './features/settings/editors.css';
import './features/home/knowledge-documents.css';
import './features/home/document-page.css';
import './ui/styles/phone-settings.css';
import '@xterm/xterm/css/xterm.css';
import './features/panels/NativeTerminal.css';
