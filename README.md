# Instagram Reach Analysis

**An AI-powered Instagram analytics and growth intelligence platform for creators and businesses.**

Instagram Reach Analysis helps creators understand their content performance through real Instagram insights, performance analytics, and AI-powered growth recommendations.

The project combines Instagram Graph API data with analytical tools and an AI Growth Coach to help users make more informed content decisions.

---

## Key Features

### 📊 Instagram Analytics
- Connect an Instagram professional account.
- Retrieve account-level and media-level insights.
- Track reach, views, likes, comments, shares, saves, and interactions.
- Analyze historical post performance.
- View performance trends and engagement metrics.

### 🤖 AI Growth Coach
- Analyze account and content performance.
- Identify high-performing posts and Reels.
- Generate personalized content recommendations.
- Suggest hooks, captions, and calls to action.
- Provide actionable growth strategies based on available analytics.

### 🎬 Reel Intelligence
- Analyze individual Reel performance.
- Compare Reel performance against account averages.
- Examine available watch-time and retention-related metrics.
- Identify content patterns and performance opportunities.

### 📈 Performance Insights
- Visualize content performance through charts.
- Analyze performance across posting days and hours.
- Compare predicted and actual reach where sufficient historical data is available.
- Provide fallback analytics when personalized prediction data is insufficient.

### 🎙️ JARVIS Voice Assistant
- Interact with the AI Growth Coach through a voice-enabled interface.
- Receive concise analytics briefings.
- Ask follow-up questions about Instagram performance.

---

## Technology Stack

| Layer | Technologies |
|---|---|
| Backend | Python, Django |
| Frontend | HTML, CSS, JavaScript |
| Database | SQLite |
| Instagram Integration | Instagram Login, Meta Graph API |
| Data Analysis | Pandas, NumPy |
| Machine Learning | Scikit-learn, XGBoost |
| AI Integration | Groq API |
| Voice Interface | Web Speech API |
| Deployment Preparation | Gunicorn, WhiteNoise |

---

## System Architecture

```text
        Instagram Professional Account
                    |
                    v
             Instagram Login
                    |
                    v
             Meta Graph API
                    |
                    v
          Django Backend Services
                    |
          +---------+---------+
          |                   |
          v                   v
     Data Storage       Analytics Engine
          |                   |
          +---------+---------+
                    |
                    v
             AI Growth Coach
                    |
          +---------+---------+
          |                   |
          v                   v
      Dashboard          JARVIS Assistant
```

---

## Getting Started

### Prerequisites

- Python 3.10 or later
- Git
- A Meta Developer account
- An eligible Instagram professional account

### 1. Clone the repository

```bash
git clone https://github.com/CODEPOET24/Insta_reach_analysis.git
cd Insta_reach_analysis
```

### 2. Create a virtual environment

```bash
python -m venv venv
```

Activate it on Windows:

```powershell
.\venv\Scripts\Activate.ps1
```

### 3. Install dependencies

```bash
pip install -r requirements.txt
```

### 4. Configure environment variables

Create your local `.env` file using `.env.example` as a reference.

Add your own Meta application credentials and AI API key according to the variables defined in the template.

**Never commit `.env` or expose API keys, access tokens, or application secrets.**

### 5. Apply database migrations

```bash
python manage.py migrate
```

### 6. Start the application

Use the provided Windows startup script:

```powershell
.\run_https.bat
```

The application is configured for local HTTPS development.

---

## Instagram API Configuration

The application integrates with Meta's Instagram Login and Graph API.

To connect an Instagram account:

1. Create an application in Meta for Developers.
2. Configure the Instagram Login product.
3. Set the OAuth redirect URI to match your application configuration.
4. Configure the required permissions.
5. Connect an eligible Instagram professional account.

**Note:** API access and available insights depend on Meta permissions, account eligibility, and development-mode restrictions.

---

## Security and Data Handling

- API credentials are stored in environment variables.
- Local database and runtime cache files are excluded from version control.
- Instagram account data is retrieved through authorized API access.
- Available metrics depend on Meta API eligibility and restrictions.

---

## Current Limitations

- Instagram insights are subject to Meta API permissions and eligibility.
- Some metrics may be unavailable for certain accounts or media.
- Personalized machine-learning predictions require sufficient historical data.
- Voice features depend on browser support.
- The project currently uses Meta Development Mode and may require additional review and configuration for broader public access.



## Project Information

**Project:** Instagram Reach Analysis  
**Version:** 8.2.3  
**Repository:** [CODEPOET24/Insta_reach_analysis](https://github.com/CODEPOET24/Insta_reach_analysis)

---

*Built to turn Instagram analytics into actionable growth intelligence.*
