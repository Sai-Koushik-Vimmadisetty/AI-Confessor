import '@fontsource-variable/alegreya';
import '@fontsource/alegreya-sans/400.css';
import '@fontsource/alegreya-sans/500.css';
import '@fontsource/alegreya-sans/700.css';
import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { ConfessorClient } from './client';
import './styles.css';
import { App } from './ui/App';

const client = new ConfessorClient();
void client.start();

const root = document.getElementById('root');
if (root) {
  createRoot(root).render(
    <StrictMode>
      <App client={client} />
    </StrictMode>,
  );
}
