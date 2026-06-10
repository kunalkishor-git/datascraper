# DataScraper: Professional Lead Generation & Outreach Platform

DataScraper is a robust, full-stack lead generation tool designed to find, extract, and reach out to business leads automatically. It combines the power of Google Maps scraping, organic search extraction, and automated email outreach into a single, user-friendly dashboard.

## 🚀 Key Features

### 1. Multi-Mode Lead Extraction
*   **Google Maps Scraper**: 
    *   **Browser Mode**: Uses automated Chrome (Selenium) to scroll and extract business details from Maps.
    *   **API Mode**: Uses the official Google Places API for high-speed, memory-efficient extraction (perfect for low-resource hosting like Render).
*   **Google Search Scraper**:
    *   **Organic Results**: Extracts organic search results using robust selectors.
    *   **SerpApi Integration**: Optional support for SerpApi to bypass CAPTCHAs and get highly accurate organic data.
*   **Contact Discovery**: Automatically visits business websites to find hidden email addresses and phone numbers.

### 2. Automated Email Outreach
*   **Campaign Management**: Create and manage multiple outreach campaigns with custom offers and CTAs.
*   **Template System**: Design reusable email templates with dynamic placeholders (e.g., `{business_name}`, `{company_services}`).
*   **AI Template Generator**: Integrated AI (OpenAI/Compatible) to generate high-converting email copy based on your business goal.
*   **Bulk Sending**: Send personalized emails to hundreds of leads in the background using Brevo (SMTP or API).

### 3. Professional Admin Dashboard
*   **Role-Based Access**: Manage Users with different roles (Admin, Manager, Contributor) and granular permissions.
*   **Centralized Settings**: Configure API keys (Google Maps, SerpApi, AI, Brevo) and business details in one place.
*   **Lead Management**: View, filter, and bulk-delete leads in a clean, interactive table.

## 🛠 Tech Stack
*   **Backend**: Python (Flask), Gunicorn
*   **Scraping**: Selenium (undetected-chromedriver), BeautifulSoup4
*   **Database**: PostgreSQL (compatible with Supabase)
*   **Infrastructure**: Docker (optimized for Linux/Render)
*   **Email**: Brevo (formerly Sendinblue)

## 📦 Local Setup

1.  **Clone the Repository**:
    ```bash
    git clone https://github.com/kunalkishor-git/datascraper.git
    cd datascraper
    ```

2.  **Install Dependencies**:
    ```bash
    python -m venv .venv
    source .venv/bin/activate  # Windows: .venv\Scripts\activate
    pip install -r requirements.txt
    ```

3.  **Configure Environment**:
    Create a `.env` file and add your credentials (see `.env.example` for a template):
    ```env
    DATABASE_URL=your_database_url
    ...
    ```

4.  **Database Setup (XAMPP/MySQL)**:
    If you are using XAMPP or a local MySQL server, you can initialize the database using the provided `setup.sql` script:
    1.  Open phpMyAdmin or your MySQL CLI.
    2.  Import `setup.sql`.
    3.  This will create the `datascraper` database and a default admin user.
    
    **Default Admin Credentials**:
    - **Email**: `admin@admin.com`
    - **Password**: `admin123`

5.  **Run the App**:
    ```bash
    python app.py
    ```

## ☁️ Deployment (Render/Docker)

This project is pre-configured for **Render** using Docker.

1.  **Memory Optimization**: The Dockerfile and `app.py` are optimized for 512MB RAM tiers.
2.  **Environment Variables**: Add all `.env` variables to your Render Web Service dashboard.
3.  **Build**: Render will automatically use the `Dockerfile` to install Chrome and setup the environment.

## 🛡 Security & Privacy
*   **Headless Browsing**: Chrome runs in a stripped-down, headless mode with over 20+ performance flags.
*   **Data Protection**: Secure authentication and permission-based routing protect lead data.
*   **Stealth**: Uses `undetected-chromedriver` to avoid bot detection during scraping.

---
Developed by [Kunal Kishor](https://github.com/kunalkishor-git)


