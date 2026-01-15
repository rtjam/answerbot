# Use an official Python slim image for a smaller footprint
FROM python:3.11-slim

# Set environment variables to prevent Python from writing .pyc files and to buffer output
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

# Set the working directory in the container
WORKDIR /app

# Install system dependencies if needed (none currently for this project)
# RUN apt-get update && apt-get install -y --no-install-recommends gcc libsqlite3-dev && rm -rf /var/lib/apt/lists/*

# Copy the requirements file first to leverage Docker cache
COPY requirements.txt .

# Install Python dependencies
RUN pip install --no-cache-dir -r requirements.txt

# Copy the rest of the application code
COPY . .

# Ensure the src directory is treated as a package (though not strictly necessary with this structure)
# RUN touch src/__init__.py

# Create a volume for the database and logs so they persist
VOLUME ["/app/data"]

# Update config to use the /app/data path for the database if preferred
# Alternatively, users can set DATABASE_FILE=/app/data/contacts.db in their .env

# Run the bot
CMD ["python", "bot.py"]
