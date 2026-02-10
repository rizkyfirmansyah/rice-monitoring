# Configuration Manager Microservice

React-based web interface for managing environment variables.

## Features

- **View all environment variables** from `.env` file
- **Edit variables** with a user-friendly interface
- **Add new variables** dynamically
- **Delete variables** with confirmation
- **Grouped navigation** with sticky sidebar
- **Responsive design** for mobile and desktop
- **Real-time validation** and error messages

## Setup

### Install Dependencies

```bash
cd web
npm install
```

### Development Mode

```bash
npm start
```

This will start the React development server on `http://localhost:3000` with hot-reload.

The development server uses a proxy to forward API requests to `http://localhost:8000`.

### Production Build

```bash
npm run build
```

This creates an optimized production build in the `build/` directory that will be served by FastAPI.

## Access

- **Development**: `http://localhost:3000/config`
- **Production**: `http://localhost:8000/config` (after building)

## API Endpoints Used

- `GET /api/config` - Get all environment variables
- `POST /api/config` - Update environment variables
- `GET /api/config/schema` - Get variable schema/metadata

## Project Structure

```
web/
├── public/
│   └── index.html          # HTML template
├── src/
│   ├── assets/
│   │   └── fonts/
│   ├── components/
│   │   ├── ConfigManager.jsx    # Main config manager component
│   │   └── ConfigManager.css   # Styles
│   ├── App.jsx              # Main app component with routing
│   ├── App.css             # App styles
│   ├── index.js            # React entry point
│   └── index.css           # Global styles
├── package.json            # Dependencies
└── README.md              # This file
```

## Features Details

### Variable Groups

Variables are automatically grouped into categories:
- Database
- Paths & Directories
- Bali Configuration
- Sentinel-1 Configuration
- Shapefiles
- Data Processing
- Model Configuration
- Redis
- API & Services
- GeoServer
- Other

### Navigation

- **Desktop**: Sticky sidebar with all groups
- **Mobile**: Collapsible dropdown menu
- **Smooth scrolling** to groups
- **Active group highlighting** as you scroll

### Variable Management

- **Edit**: Click on any input field to edit
- **Add**: Click "+ Add Variable" button
- **Delete**: Click × button on any variable
- **Save**: Click "Save Configuration" to write to `.env`
- **Reset**: Click "Reset" to discard unsaved changes

### Security

- Sensitive fields (passwords, URLs) are masked
- Values are only saved when you click "Save Configuration"
- Changes are written directly to the `.env` file


