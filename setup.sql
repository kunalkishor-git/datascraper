-- Database Setup for Data Scraper (MySQL/XAMPP Compatible)
-- Database: datascraper

CREATE DATABASE IF NOT EXISTS datascraper;
USE datascraper;

-- 1. Users Table
CREATE TABLE IF NOT EXISTS users (
    id INT AUTO_INCREMENT PRIMARY KEY,
    full_name VARCHAR(150) NOT NULL,
    email VARCHAR(150) NOT NULL UNIQUE,
    password VARCHAR(64) NOT NULL,
    role ENUM('admin', 'manager', 'contributor') NOT NULL DEFAULT 'contributor',
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    can_view_all_leads BOOLEAN NOT NULL DEFAULT TRUE,
    can_use_maps_api BOOLEAN NOT NULL DEFAULT FALSE,
    status ENUM('active', 'blocked') NOT NULL DEFAULT 'active',
    perm_scraper BOOLEAN DEFAULT FALSE,
    perm_leads BOOLEAN DEFAULT FALSE,
    perm_templates BOOLEAN DEFAULT FALSE,
    perm_campaigns BOOLEAN DEFAULT FALSE,
    perm_company BOOLEAN DEFAULT FALSE,
    perm_email BOOLEAN DEFAULT FALSE,
    perm_users BOOLEAN DEFAULT FALSE,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- 2. Leads Table
CREATE TABLE IF NOT EXISTS leads (
    id INT AUTO_INCREMENT PRIMARY KEY,
    business_name VARCHAR(255) DEFAULT 'N/A',
    website TEXT,
    phone VARCHAR(100) DEFAULT 'N/A',
    email TEXT,
    address TEXT,
    rating VARCHAR(50) DEFAULT 'N/A',
    snippet TEXT,
    tags_matched TEXT,
    social_data JSON DEFAULT NULL,
    source VARCHAR(100),
    scraped_by_user_id INT DEFAULT NULL,
    email_sent BOOLEAN DEFAULT FALSE,
    sent_to_email VARCHAR(150) DEFAULT NULL,
    sent_at TIMESTAMP NULL DEFAULT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (scraped_by_user_id) REFERENCES users(id) ON DELETE SET NULL
);

-- 3. App Settings Table
CREATE TABLE IF NOT EXISTS app_settings (
    setting_key VARCHAR(100) PRIMARY KEY,
    setting_value TEXT DEFAULT NULL
);

-- 4. Default Admin User
-- Email: admin@admin.com | Password: admin123
INSERT INTO users (
    full_name, 
    email, 
    password, 
    role, 
    is_active, 
    can_view_all_leads, 
    can_use_maps_api,
    perm_scraper, 
    perm_leads, 
    perm_templates, 
    perm_campaigns, 
    perm_company, 
    perm_email, 
    perm_users
) VALUES (
    'System Admin',
    'admin@admin.com',
    'ba1a1869e31787e0ff94f525259d2502c9ba539f21a11174c56a61cb83ac22ae',
    'admin',
    TRUE,
    TRUE,
    TRUE,
    TRUE,
    TRUE,
    TRUE,
    TRUE,
    TRUE,
    TRUE,
    TRUE
) ON DUPLICATE KEY UPDATE role='admin';
