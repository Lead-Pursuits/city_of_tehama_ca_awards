# city_of_tehama_ca_awards

A Python crawler build with Pydoll

## ⚡️ Quick Start

### 1. Installation
-   **Prerequisites:** Ensure you have the following installed:
    * [uv](https://docs.astral.sh/uv/) (for Python dependency management)
    * [Docker](https://docs.docker.com/engine/install/) (for container testing)


```bash
# Install dependencies
uv sync
```

### 2. Configuration
Ensure your `.env` file is set up (it was created automatically).
| Variable | Description |
| :--- | :--- |
| `GITHUB_TOKEN` | **Required.** A [GitHub PAT](https://github.com/settings/tokens) with `repo` scope. Needed to install private dependencies like `schema-source`. |
| `MONGO_URL` | MongoDB connection string (e.g., Atlas or local). |
| `MONGO_DATABASE` | Name of the database to write data to. |
| `PROXY` | (Optional) SOCKS5/HTTP proxy URL. |
| `DEBUG` | `true` for rich logging; `false` for JSON/Cloud logging. |


## 🏃‍♂️ Running the Crawler

### Local Development
To run the crawler directly on your machine:
```bash
    # Run the module
    # Note: Ensure you use the snake_case name of your project
    uv run python -m city_of_tehama_ca_awards
```

### Docker
This project includes a Docker setup with Xvfb to run headful browsers in a containerized environment.
```bash
    # Build and start the container
    docker compose up --build
```

## 🧪 Testing
Run the test suite using `pytest`:
```bash
    uv run pytest
```

## 🚀 Deployment
### Cloud Run
This project is configured for Google Cloud Run. The cloudbuild.yaml file handles the build and deployment process.
1. Triggers: The build is typically triggered by a push to the main branch.
2. Dockerfile: The included Dockerfile builds a production-ready image with all necessary browser dependencies.
